#!/usr/bin/env python3
"""
Talk to Hyperion on a real board: an Arty A7-100T (or a ULX3S 85F) plugged into a Jetson, a Windows or
Linux PC, or a Mac. On Windows, use  py  instead of  python3  in the lines below.

    python3 host/hyperion_board.py ping                # is it there? what is it?
    python3 host/hyperion_board.py test                # the self-test: every command, checked against Python
    python3 host/hyperion_board.py matmul 64 256 64    # multiply a 64×256 by a 256×64, in 16×16 tiles
    python3 host/hyperion_board.py net                 # a small neural network, layer by layer on the board
    python3 host/hyperion_board.py bench               # how fast: the tile, and the wire
    python3 host/hyperion_board.py stats               # what it has done, and what went wrong
    python3 host/hyperion_board.py leds 101010         # take the LEDs over (leds off gives them back)

        --port /dev/ttyUSB1   which serial port, like COM4 on Windows (without it, it tries each one until Hyperion answers)
        --baud 2000000        the board's speed (the Arty's bitstream: 2,000,000 bits a second; the ULX3S's: 1,000,000).
                              Without it, it tries 2,000,000 and then 1,000,000.

The size of the tile (16×16 on the big boards) comes from the board itself: its PING says it.

The same code runs the virtual board (tools/hwtest.py): the commands, the tiling and the checks are
all in here, and only the wire is different. Python's standard library only: nothing to install, except on
Windows, which needs pyserial once:  py -m pip install pyserial

How Hyperion is spoken to (verilog/hyperion_tpu.v in the hyperion repo has the whole list):
    command:  A5  command  length (2 bytes, low first)  payload  check
    answer:   5A  status   length (2 bytes, low first)  payload  check
    check = every byte after A5 (or 5A), XORed together
"""

import argparse
import glob
import os
import random
import select
import sys
import time

PING, LOAD_A, LOAD_B, MATMUL, READ, STATS, LEDS, ECHO = 0x01, 0x10, 0x11, 0x20, 0x30, 0x40, 0x50, 0x60
NAMES = {PING: 'PING', LOAD_A: 'LOAD_A', LOAD_B: 'LOAD_B', MATMUL: 'MATMUL', READ: 'READ', STATS: 'STATS',
         LEDS: 'LEDS', ECHO: 'ECHO'}
OK, E_CHECK, E_COMMAND, E_LENGTH, E_SHAPE, E_TIMEOUT = 0x00, 0xE1, 0xE2, 0xE3, 0xE4, 0xE5
STATUS = {OK: 'OK', E_CHECK: 'wrong check byte', E_COMMAND: 'unknown command', E_LENGTH: 'wrong length',
          E_SHAPE: "A and B don't fit together", E_TIMEOUT: 'the command stopped halfway'}
TILE = 16                  # the big boards' tile; a board's PING says its own
BAUD = 2_000_000           # the Arty's bitstream (a ULX3S's is 1,000,000: open() tries both)
MHZ = 100                  # the Arty runs Hyperion at 100 MHz


class BoardError(Exception):
    pass


# ── the bytes on the wire ───────────────────────────────────────────────────────────────────────────

def xor(data):
    x = 0
    for b in data:
        x ^= b
    return x


def frame(cmd, payload=b''):
    """A command, ready to send."""
    payload = bytes(payload)
    n = len(payload)
    body = bytes([cmd, n & 0xFF, (n >> 8) & 0xFF]) + payload
    return b'\xA5' + body + bytes([xor(body)])


class Answer:
    def __init__(self, status, payload, check_ok=True):
        self.status, self.payload, self.check_ok = status, bytes(payload), check_ok

    @property
    def ok(self):
        return self.status == OK and self.check_ok

    def why(self):
        if not self.check_ok:
            return "the answer's check byte was wrong (garbled on the wire)"
        return STATUS.get(self.status, 'status %02X' % self.status)

    def __repr__(self):
        return 'Answer(%s, %d bytes)' % (self.why(), len(self.payload))


def parse(stream):
    """Every complete answer in a stream of bytes → ([Answer], bytes left over). Bytes before a 5A are skipped."""
    out, i, data = [], 0, bytes(stream)
    while True:
        j = data.find(b'\x5A', i)
        if j < 0 or j + 4 > len(data):
            return out, data[j:] if j >= 0 else b''
        status, n = data[j + 1], data[j + 2] | (data[j + 3] << 8)
        if j + 5 + n > len(data):
            return out, data[j:]
        payload = data[j + 4:j + 4 + n]
        check = data[j + 4 + n]
        out.append(Answer(status, payload, check == xor(data[j + 1:j + 4 + n])))
        i = j + 5 + n


def s8(b):
    return b - 256 if b > 127 else b


def s32(data, at):
    v = data[at] | (data[at + 1] << 8) | (data[at + 2] << 16) | (data[at + 3] << 24)
    return v - (1 << 32) if v & 0x80000000 else v


def u(data, at, n):
    return sum(data[at + k] << (8 * k) for k in range(n))


# ── the maths, in Python, the same way Hyperion does it ─────────────────────────────────────────────

def post(x, relu=False, shift=None):
    """What READ does after the multiply: ReLU, then (for int8) round, shift right and clamp."""
    if relu and x < 0:
        x = 0
    if shift is None:
        return x
    if shift > 0:
        x = (x + (1 << (shift - 1))) >> shift          # Python's >> rounds down, like the chip's >>>
    return max(-128, min(127, x))


def ref_matmul(A, B, relu=False, shift=None):
    """C = A × B, the slow way, to check Hyperion's answers."""
    K, N = len(B), len(B[0])
    return [[post(sum(row[k] * B[k][j] for k in range(K)), relu, shift) for j in range(N)] for row in A]


def rand_matrix(rows, cols, rng, lo=-128, hi=127):
    return [[rng.randint(lo, hi) for _ in range(cols)] for _ in range(rows)]


# ── steps: one command each, and what to do with its answer ────────────────────────────────────────

class Step:
    """One command. "then" gets its Answer (or None if none came). raw: exact bytes to send instead."""

    def __init__(self, cmd, payload=b'', label='', then=None, raw=None, answer=True, out_bytes=0):
        self.cmd = cmd
        self.data = bytes(raw) if raw is not None else frame(cmd, payload)
        self.label = label or NAMES.get(cmd, 'command %02X' % cmd)
        self.then = then
        self.answer = answer            # False: no answer is expected (it's cut off, say)
        self.out_bytes = out_bytes      # how long the answer is, roughly (for timeouts)
        self.got = None

    def done(self, ans):
        self.got = ans
        if self.then:
            self.then(ans)


def plan_matmul(A, B, relu=False, shift=None, kmax=256, label='matmul', tile=None):
    """The steps for C = A × B of any size: tiles of C (16×16 on the big boards), K in pieces of at most kmax.
    Returns (steps, result) where result() is C once every step has its answer.
    When K fits, Hyperion does ReLU and the int8 rounding itself; when it doesn't, it sends the
    32-bit sums of each piece, and they're added up (and rounded) here, exactly the same way."""
    T = tile or TILE
    M, K, N = len(A), len(A[0]), len(B[0])
    if len(B) != K:
        raise ValueError('A is %d×%d and B is %d×%d: A\'s columns must match B\'s rows' % (M, K, len(B), N))
    pieces = [(k0, min(kmax, K - k0)) for k0 in range(0, K, kmax)]
    on_chip = len(pieces) == 1
    C = [[0] * N for _ in range(M)]
    problems = []
    steps = []

    def store(i0, j0, int8):
        def got(ans):
            if ans is None or not ans.ok:
                problems.append('%s tile (%d, %d): %s' % (label, i0, j0, ans.why() if ans else 'no answer'))
                return
            for t in range(T * T):
                i, j = i0 + t // T, j0 + t % T
                if i < M and j < N:
                    C[i][j] += s8(ans.payload[t]) if int8 else s32(ans.payload, 4 * t)
        return got

    def expect(what):
        def got(ans):
            if ans is None or not ans.ok:
                problems.append('%s %s: %s' % (label, what, ans.why() if ans else 'no answer'))
        return got

    for i0 in range(0, M, T):
        for k0, kk in pieces:
            a = bytes((A[i0 + i][k0 + k] & 0xFF) if i0 + i < M else 0 for k in range(kk) for i in range(T))
            steps.append(Step(LOAD_A, a, '%s LOAD_A rows %d-%d' % (label, i0, i0 + T - 1), expect('LOAD_A'), out_bytes=7))
            for j0 in range(0, N, T):
                b = bytes((B[k0 + k][j0 + j] & 0xFF) if j0 + j < N else 0 for k in range(kk) for j in range(T))
                steps.append(Step(LOAD_B, b, '%s LOAD_B' % label, expect('LOAD_B'), out_bytes=7))
                steps.append(Step(MATMUL, b'', '%s MATMUL' % label, expect('MATMUL'), out_bytes=9))
                int8 = on_chip and shift is not None
                mode = (2 if int8 else 0) | (1 if (on_chip and relu) else 0)
                steps.append(Step(READ, bytes([mode, (shift or 0) if int8 else 0]), '%s READ' % label, store(i0, j0, int8),
                                  out_bytes=5 + (T * T if int8 else 4 * T * T)))

    def result():
        if problems:
            raise BoardError('; '.join(problems[:3]))
        if on_chip:
            return C
        return [[post(x, relu, shift) for x in row] for row in C]
    return steps, result


# ── the wire: a real serial port ────────────────────────────────────────────────────────────────────

class SerialLink:
    """A serial port, set up by hand (termios), so nothing needs installing. Linux and Mac."""

    def __init__(self, port, baud=BAUD):
        import termios
        self.port, self.baud = port, baud
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            iflag, oflag, cflag, lflag, _, _, cc = termios.tcgetattr(self.fd)
            iflag &= ~(termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.ISTRIP | termios.INLCR |
                       termios.IGNCR | termios.ICRNL | termios.IXON | termios.IXOFF | termios.IXANY)
            oflag &= ~termios.OPOST
            lflag &= ~(termios.ECHO | termios.ECHONL | termios.ICANON | termios.ISIG | termios.IEXTEN)
            cflag &= ~(termios.CSIZE | termios.PARENB | termios.CSTOPB | getattr(termios, 'CRTSCTS', 0))
            cflag |= termios.CS8 | termios.CREAD | termios.CLOCAL
            speed = getattr(termios, 'B%d' % baud, None)
            mac_speed = speed is None and sys.platform == 'darwin'   # a Mac has no B1000000: it's set after, below
            if speed is None and not mac_speed:
                raise BoardError('this computer\'s serial ports can\'t do %d baud' % baud)
            cc[termios.VMIN], cc[termios.VTIME] = 0, 0
            base = termios.B38400 if mac_speed else speed
            termios.tcsetattr(self.fd, termios.TCSANOW, [iflag, oflag, cflag, lflag, base, base, cc])
            if mac_speed:
                import array
                import fcntl
                fcntl.ioctl(self.fd, 0x80045402, array.array('i', [baud]), 1)   # IOSSIOSPEED: any speed the chip can do
            termios.tcflush(self.fd, termios.TCIOFLUSH)
        except Exception:
            os.close(self.fd)
            raise

    def write(self, data):
        view = memoryview(bytes(data))
        while view:
            select.select([], [self.fd], [], 1.0)
            try:
                n = os.write(self.fd, view)
            except BlockingIOError:
                continue
            view = view[n:]

    def read(self, n, timeout):
        out, end = bytearray(), time.time() + timeout
        while len(out) < n:
            left = end - time.time()
            if left <= 0:
                break
            r, _, _ = select.select([self.fd], [], [], left)
            if r:
                try:
                    out += os.read(self.fd, n - len(out))
                except BlockingIOError:
                    pass
        return bytes(out)

    def flush(self):
        while self.read(4096, 0.05):
            pass

    def close(self):
        os.close(self.fd)


WINDOWS = os.name == 'nt'   # Windows has no termios: its serial ports go through pyserial
PYSERIAL = 'on Windows, the host program needs pyserial: run  py -m pip install pyserial  once, then try again'


class PySerialLink:
    """A serial port through pyserial, for Windows (which has no termios)."""

    def __init__(self, port, baud=BAUD):
        try:
            import serial
        except ImportError:
            raise BoardError(PYSERIAL)
        self.port, self.baud = port, baud
        try:
            self.s = serial.serial_for_url(port, baud, timeout=0.05, write_timeout=2.0)
        except (serial.SerialException, ValueError) as e:
            raise OSError(str(e))

    def write(self, data):
        self.s.write(bytes(data))
        self.s.flush()

    def read(self, n, timeout):
        out, end = bytearray(), time.time() + timeout
        while len(out) < n:
            left = end - time.time()
            if left <= 0:
                break
            self.s.timeout = min(left, 0.05)
            out += self.s.read(n - len(out))
        return bytes(out)

    def flush(self):
        while self.read(4096, 0.05):
            pass

    def close(self):
        self.s.close()


def open_link(port, baud):
    return PySerialLink(port, baud) if WINDOWS else SerialLink(port, baud)


class FakeLink:
    """A pretend board: Hyperion's commands worked out in Python, so you can try this program before the
    real board arrives (--fake). It answers exactly what verilog/hyperion_tpu.v answers."""

    def __init__(self, kmax=256, mhz=MHZ, n=TILE):
        self.port, self.baud, self.kmax, self.mhz, self.n = 'a pretend board (--fake)', BAUD, kmax, mhz, n
        self.inbox, self.outbox = bytearray(), bytearray()
        self.a = self.b = None
        self.mode = self.shift = 0
        self.C = [0] * (n * n)
        self.n_mm = self.macs = self.last = self.errors = 0
        self.leds = 0

    def write(self, data):
        self.inbox += data
        while True:
            i = self.inbox.find(b'\xA5')
            if i < 0:
                self.inbox.clear()
                return
            del self.inbox[:i]
            if len(self.inbox) < 4:
                return
            cmd, n = self.inbox[1], self.inbox[2] | (self.inbox[3] << 8)
            if len(self.inbox) < 5 + n:
                return
            body, chk = bytes(self.inbox[1:4 + n]), self.inbox[4 + n]
            del self.inbox[:5 + n]
            self.outbox += self.answer(cmd, body[3:], chk == xor(body))

    def answer(self, cmd, p, good):
        def say(status, payload=b''):
            if status != OK:
                self.errors += 1
            body = bytes([status, len(payload) & 255, len(payload) >> 8]) + bytes(payload)
            return b'\x5A' + body + bytes([xor(body)])
        n = len(p)
        sizes = {PING: n == 0, MATMUL: n == 0, STATS: n == 0, READ: n == 2, LEDS: n == 1,
                 LOAD_A: 0 < n <= self.n * self.kmax and n % self.n == 0,
                 LOAD_B: 0 < n <= self.n * self.kmax and n % self.n == 0,
                 ECHO: 0 < n <= 64}
        if cmd not in sizes:
            return say(E_COMMAND)
        if not sizes[cmd]:
            return say(E_LENGTH)
        if not good:
            if cmd == LOAD_A:
                self.a = None
            if cmd == LOAD_B:
                self.b = None
            return say(E_CHECK)
        if cmd == PING:
            return say(OK, b'HYP2' + bytes([2, self.n, self.kmax & 255, self.kmax >> 8, self.mhz]))
        if cmd in (LOAD_A, LOAD_B):
            T = self.n
            rows = [[s8(x) for x in p[k * T:k * T + T]] for k in range(n // T)]
            if cmd == LOAD_A:
                self.a = rows
            else:
                self.b = rows
            return say(OK, bytes([(n // self.n) & 255, (n // self.n) >> 8]))
        if cmd == MATMUL:
            if not self.a or not self.b or len(self.a) != len(self.b):
                return say(E_SHAPE)
            K = len(self.a)
            T = self.n
            self.C = [sum(self.a[k][i] * self.b[k][j] for k in range(K)) for i in range(T) for j in range(T)]
            self.last = K + 2 * T + 7
            self.n_mm += 1
            self.macs += T * T * K
            return say(OK, self.last.to_bytes(4, 'little'))
        if cmd == READ:
            relu, int8, shift = p[0] & 1, p[0] & 2, p[1] & 31
            if int8:
                return say(OK, bytes(post(c, relu, shift) & 255 for c in self.C))
            return say(OK, b''.join((post(c, relu) & 0xFFFFFFFF).to_bytes(4, 'little') for c in self.C))
        if cmd == STATS:
            return say(OK, b''.join(v.to_bytes(w, 'little') for v, w in (
                (self.n_mm, 4), (self.macs & 0xFFFFFFFF, 4), (self.last, 4), (self.errors & 0xFFFF, 2), (0, 2))))
        if cmd == LEDS:
            self.leds = p[0]
            return say(OK)
        return say(OK, p)                   # ECHO

    def read(self, n, timeout):
        out = bytes(self.outbox[:n])
        del self.outbox[:n]
        return out

    def flush(self):
        self.outbox.clear()

    def close(self):
        pass


def read_answer(link, timeout=2.0):
    """The next answer from the board, or None if it doesn't come in time."""
    end = time.time() + timeout
    while True:
        b = link.read(1, max(0.0, end - time.time()))
        if not b:
            return None
        if b == b'\x5A':
            break
    head = link.read(3, max(0.05, end - time.time()))
    if len(head) < 3:
        return None
    n = head[1] | (head[2] << 8)
    rest = link.read(n + 1, max(0.2, end - time.time()))
    if len(rest) < n + 1:
        return None
    return Answer(head[0], rest[:n], rest[n] == xor(head + rest[:n]))


def find_ports():
    if WINDOWS:
        try:
            from serial.tools import list_ports
        except ImportError:
            raise BoardError(PYSERIAL)
        # the Arty's FTDI chip first; Windows numbers its ports COM3, COM4 ...
        found = list_ports.comports()
        return [p.device for p in sorted(found, key=lambda p: ('FTDI' not in (p.manufacturer or ''), p.device))]
    pats = ['/dev/ttyUSB*', '/dev/ttyACM*', '/dev/cu.usbserial*', '/dev/cu.usbmodem*']
    ports = sorted({p for pat in pats for p in glob.glob(pat)})
    # an Arty shows up as two ports (the serial one is the second); a ULX3S as one
    return sorted(ports, key=lambda p: (not p.endswith('1'), p))


class Hyperion:
    """Hyperion on a real board. Every method sends commands and waits for the answers."""

    def __init__(self, link, timeout=2.0):
        self.link, self.timeout = link, timeout
        self.info = None
        self.wire_seconds = 0.0

    @classmethod
    def open(cls, port=None, baud=None, fake=False):
        if fake:
            h = cls(FakeLink())
            h.ping()
            return h
        tried = []
        for p in ([port] if port else find_ports()):
            for b in ([baud] if baud else [BAUD, 1_000_000]):
                try:
                    link = open_link(p, b)
                except (OSError, BoardError) as e:
                    tried.append('%s at %d (%s)' % (p, b, e))
                    break
                h = cls(link, timeout=1.0)
                try:
                    link.flush()
                    h.ping()
                    h.timeout = 2.0 + 300000.0 / b
                    return h
                except BoardError as e:
                    tried.append('%s at %d (%s)' % (p, b, e))
                    link.close()
        if not tried:
            raise BoardError('no serial ports found. Is the board plugged in, with a USB cable that carries data?')
        raise BoardError('Hyperion didn\'t answer on: ' + ', '.join(tried) +
                         '. Is the bitstream loaded? (openFPGALoader -b arty_a7_100t hyperion_arty_a7.bit, or Vivado\'s Hardware Manager)')

    def run(self, steps):
        """Each step in turn: send it, wait for its answer, hand the answer over."""
        for st in steps:
            t0 = time.time()
            self.link.write(st.data)
            ans = read_answer(self.link, self.timeout + st.out_bytes * 20.0 / self.link.baud) if st.answer else None
            self.wire_seconds += time.time() - t0
            if st.answer and ans is None:
                st.done(None)
                raise BoardError('no answer to %s' % st.label)
            st.done(ans)
        return steps

    def one(self, cmd, payload=b'', what=''):
        st = Step(cmd, payload, what)
        self.run([st])
        if not st.got.ok:
            raise BoardError('%s: %s' % (st.label, st.got.why()))
        return st.got.payload

    def ping(self):
        p = self.one(PING)
        if len(p) != 9 or p[:3] != b'HYP':
            raise BoardError('something answered, but it isn\'t Hyperion (%r)' % p[:9])
        self.info = {'name': p[:4].decode('ascii', 'replace'), 'version': p[4], 'n': p[5], 'kmax': p[6] | (p[7] << 8), 'mhz': p[8]}
        return self.info

    def matmul(self, A, B, relu=False, shift=None):
        info = self.info or self.ping()
        steps, result = plan_matmul(A, B, relu, shift, info['kmax'], tile=info['n'])
        self.run(steps)
        return result()

    def stats(self):
        return stats_of(self.one(STATS))

    def leds(self, bits=None):
        self.one(LEDS, bytes([0 if bits is None else 0x80 | (bits & 0x3F)]))

    def echo(self, data):
        return self.one(ECHO, data)

    def close(self):
        self.link.close()


def stats_of(p):
    return {'matmuls': u(p, 0, 4), 'macs': u(p, 4, 4), 'last_clocks': u(p, 8, 4), 'errors': u(p, 12, 2),
            'link_errors': u(p, 14, 2) if len(p) >= 16 else 0}


# ── the self-test: the same checks for the real board and the virtual one ──────────────────────────

class Checks:
    def __init__(self):
        self.results = []

    def __call__(self, ok, text):
        self.results.append((bool(ok), text))

    @property
    def failed(self):
        return [t for ok, t in self.results if not ok]


def answer_is(check, what, status=OK, test=None):
    """A "then" for a Step: the answer has this status (and passes test(payload), if given)."""
    def got(ans):
        if ans is None:
            check(False, '%s: no answer' % what)
        elif not ans.check_ok:
            check(False, '%s: %s' % (what, ans.why()))
        elif ans.status != status:
            check(False, '%s: %s, should be %s' % (what, ans.why(), STATUS.get(status, status)))
        elif test is not None:
            problem = test(ans.payload)
            check(not problem, '%s%s' % (what, (': ' + problem) if problem else ''))
        else:
            check(True, what)
    return got


def ping_test(kmax=None, mhz=MHZ, tile=None):
    T = tile or TILE

    def test(p):
        if len(p) != 9 or p[:4] != b'HYP2':
            return 'it said %r, not HYP2' % p[:4]
        if p[5] != T:
            return 'a %d×%d tile, not %d×%d' % (p[5], p[5], T, T)
        if kmax is not None and (p[6] | (p[7] << 8)) != kmax:
            return 'K up to %d, not %d' % (p[6] | (p[7] << 8), kmax)
        if p[8] != mhz:
            return '%d MHz, not %d' % (p[8], mhz)
        return ''
    return test


def matmul_steps(check, A, B, relu, shift, kmax, what, tile=None):
    """The steps for one product, and a last check that every number is right."""
    steps, result = plan_matmul(A, B, relu, shift, kmax, what, tile)
    want = ref_matmul(A, B, relu, shift)
    M, K, N = len(A), len(A[0]), len(B[0])
    kind = ('int8, shift %d' % shift if shift is not None else 'int32') + (', ReLU' if relu else '')

    def last(ans):
        try:
            got = result()
        except BoardError as e:
            check(False, '%s: %s' % (what, e))
            return
        wrong = sum(1 for i in range(M) for j in range(N) if got[i][j] != want[i][j])
        check(wrong == 0, '%s: %d×%d × %d×%d (%s)%s' % (what, M, K, K, N, kind,
              ', every number right' if not wrong else ': %d of %d numbers wrong' % (wrong, M * N)))
    inner = steps[-1].then

    def both(ans):
        inner(ans)
        last(ans)
    steps[-1].then = both
    return steps


def selftest_steps(check, rng, kmax=256, mhz=MHZ, big=True, tile=None):
    """The steps of the self-test: what a careful host would check on a new board."""
    T = tile or TILE
    steps = [Step(PING, then=answer_is(check, 'PING: it says HYP2, %d×%d tile' % (T, T), test=ping_test(kmax, mhz, T)), out_bytes=14)]
    data = bytes(rng.randrange(256) for _ in range(64))
    steps.append(Step(ECHO, data, then=answer_is(check, 'ECHO: 64 bytes there and back',
                                                     test=lambda p: '' if p == data else 'they came back different'), out_bytes=69))
    for K in ([1, 8, 37] + ([kmax] if big else [])):
        A, B = rand_matrix(T, K, rng), rand_matrix(K, T, rng)
        steps += matmul_steps(check, A, B, False, None, kmax, 'C = A × B, K = %d' % K, T)
    A, B = rand_matrix(T, 16, rng), rand_matrix(16, T, rng)
    steps += matmul_steps(check, A, B, True, 7, kmax, 'ReLU + int8', T)
    A, B = rand_matrix(T + 12, 24, rng), rand_matrix(24, T + 4, rng)
    steps += matmul_steps(check, A, B, False, None, kmax, 'tiled', T)
    # mistakes a host can make: the board must say what's wrong, and carry on
    bad = bytearray(frame(ECHO, b'\x11\x22'))
    bad[-1] ^= 0xFF
    steps.append(Step(ECHO, raw=bad, label='a wrong check byte', then=answer_is(check, 'a wrong check byte → E1', E_CHECK), out_bytes=5))
    steps.append(Step(0x77, label='a command it doesn\'t know', then=answer_is(check, 'an unknown command → E2', E_COMMAND), out_bytes=5))
    steps.append(Step(LOAD_A, b'\x01\x02\x03', then=answer_is(check, 'LOAD_A with 3 bytes → E3', E_LENGTH), out_bytes=5))
    steps.append(Step(LOAD_A, bytes(T * 4), then=answer_is(check, 'LOAD_A, K = 4', test=lambda p: '' if p == b'\x04\x00' else 'K is %r' % p), out_bytes=7))
    steps.append(Step(LOAD_B, bytes(T * 5), then=answer_is(check, 'LOAD_B, K = 5', test=lambda p: '' if p == b'\x05\x00' else 'K is %r' % p), out_bytes=7))
    steps.append(Step(MATMUL, then=answer_is(check, 'A and B that don\'t fit → E4', E_SHAPE), out_bytes=5))
    steps.append(Step(PING, then=answer_is(check, 'PING again: fine after all that', test=ping_test(kmax, mhz, T)), out_bytes=14))
    return steps


def stats_step(check, matmuls=None, errors=None, link_errors=0):
    def test(p):
        s = stats_of(p)
        if matmuls is not None and s['matmuls'] != matmuls:
            return '%d multiplies, should be %d' % (s['matmuls'], matmuls)
        if errors is not None and s['errors'] != errors:
            return '%d mistakes counted, should be %d' % (s['errors'], errors)
        if link_errors is not None and s['link_errors'] != link_errors:
            return '%d link errors, should be %d' % (s['link_errors'], link_errors)
        return ''
    return Step(STATS, then=answer_is(check, 'STATS: %s multiplies, %s mistakes counted' % (
        '?' if matmuls is None else matmuls, '?' if errors is None else errors), test=test), out_bytes=21)


# ── the command line ────────────────────────────────────────────────────────────────────────────────

def show(M, rows=4, cols=8):
    for row in M[:rows]:
        print('    ' + ' '.join('%8d' % x for x in row[:cols]) + (' …' if len(row) > cols else ''))
    if len(M) > rows:
        print('    …')


def main(argv):
    ap = argparse.ArgumentParser(description='Talk to Hyperion on a real board.')
    ap.add_argument('what', nargs='?', default='ping', choices=['ping', 'test', 'matmul', 'net', 'bench', 'stats', 'leds'])
    ap.add_argument('args', nargs='*')
    ap.add_argument('--port', help='the serial port, like /dev/ttyUSB1 or COM4 (it looks by itself if you leave it out)')
    ap.add_argument('--baud', type=int, default=None)
    ap.add_argument('--seed', type=int, default=None)
    ap.add_argument('--fake', action='store_true', help='no board yet? a pretend one, worked out in Python')
    a = ap.parse_args(argv)
    rng = random.Random(a.seed)
    try:
        h = Hyperion.open(a.port, a.baud, a.fake)
    except BoardError as e:
        print('✗ ' + str(e))
        return 1
    info = h.info
    print('✓ Hyperion on %s: %s v%d, a %d×%d tile, K up to %d, %d MHz' % (
        h.link.port, info['name'], info['version'], info['n'], info['n'], info['kmax'], info['mhz']))
    try:
        if a.what == 'test':
            check = Checks()
            before = h.stats()
            h.run(selftest_steps(check, rng, info['kmax'], info['mhz'], tile=info['n']))
            after = h.stats()
            check(after['link_errors'] == before['link_errors'], 'no bytes lost or garbled on the wire (%d link errors)' % (
                after['link_errors'] - before['link_errors']))
            for ok, text in check.results:
                print(('  ✓ ' if ok else '  ✗ ') + text)
            print('%s: %d of %d checks passed' % ('Hyperion board working!' if not check.failed else 'PROBLEMS',
                                                   len(check.results) - len(check.failed), len(check.results)))
            return 1 if check.failed else 0
        if a.what == 'matmul':
            M, K, N = (int(x) for x in (a.args + ['16', '64', '16'][len(a.args):])[:3])
            A, B = rand_matrix(M, K, rng), rand_matrix(K, N, rng)
            t0 = time.time()
            C = h.matmul(A, B)
            took = time.time() - t0
            ok = C == ref_matmul(A, B)
            print('C = A × B: %d×%d × %d×%d in %.2f s, %s' % (M, K, K, N, took, 'every number right ✓' if ok else 'WRONG ✗'))
            show(C)
            return 0 if ok else 1
        if a.what == 'net':
            return net_demo(h, rng)
        if a.what == 'bench':
            return bench(h, rng)
        if a.what == 'stats':
            for k, v in h.stats().items():
                print('  %-12s %s' % (k, format(v, ',')))
            return 0
        if a.what == 'leds':
            arg = (a.args or ['off'])[0]
            h.leds(None if arg == 'off' else int(arg, 2))
            print('LEDs: ' + ('back to normal' if arg == 'off' else arg))
            return 0
        return 0
    except BoardError as e:
        print('✗ ' + str(e))
        return 1
    finally:
        h.close()


def net_demo(h, rng):
    """A tiny neural network: 32 inputs → 64 → 64 → 10, int8 weights, ReLU. Every layer on the board."""
    sizes, batch = [32, 64, 64, 10], 16
    X = rand_matrix(sizes[0], batch, rng)
    layers = [rand_matrix(sizes[i + 1], sizes[i], rng, -20, 20) for i in range(len(sizes) - 1)]
    a_hw, a_py = X, X
    t0 = time.time()
    for n, W in enumerate(layers):
        last = n == len(layers) - 1
        a_hw = h.matmul(W, a_hw, relu=not last, shift=None if last else 8)
        a_py = ref_matmul(W, a_py, relu=not last, shift=None if last else 8)
        print('  layer %d: %d × %d weights · %s' % (n + 1, len(W), len(W[0]), 'same as Python ✓' if a_hw == a_py else 'DIFFERENT ✗'))
    guess = [max(range(sizes[-1]), key=lambda r: a_hw[r][c]) for c in range(batch)]
    print('  %d inputs through the network in %.2f s; its answers: %s' % (batch, time.time() - t0, guess))
    return 0 if a_hw == a_py else 1


def bench(h, rng):
    info = h.info
    K = info['kmax']
    T = info['n']
    A, B = rand_matrix(T, K, rng), rand_matrix(K, T, rng)
    t0 = time.time()
    h.wire_seconds = 0
    h.matmul(A, B)
    took = time.time() - t0
    clocks = h.stats()['last_clocks']
    macs = T * T * K
    print('one %d×%d × %d×%d product (%s multiply-adds):' % (T, K, K, T, format(macs, ',')))
    print('  the tile:  %d clocks = %.1f µs at %d MHz → %.2f billion multiply-adds a second' % (
        clocks, clocks / info['mhz'], info['mhz'], macs * info['mhz'] / clocks / 1000.0))
    print('  the wire:  %.3f s for the whole thing (the numbers go over a %d-baud serial line)' % (took, h.link.baud))
    print('  the tile is %d× faster than the wire can feed it: the next board upgrade is a faster link' % max(1, round(took / (clocks / info['mhz'] / 1e6))))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

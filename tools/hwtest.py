#!/usr/bin/env python3
"""
The virtual board test: Hyperion on a Tang Nano 20K, in simulation, with the real world around it.

Each scenario is something that happens to a real board: power coming on, a computer whose clock runs
3.5% fast, noise on the wire, someone pressing reset in the middle of a command, a program that stops
halfway through a command, commands sent faster than Hyperion can answer them... The computer's side
is host/hyperion_board.py, the same program that talks to the real board: only the wire is different.
sim/board_tb.v is the board, the wire, the buttons and the LEDs.

    python3 tools/hwtest.py               every scenario
    python3 tools/hwtest.py --quick       the quicker ones (the Lab runs these)
    python3 tools/hwtest.py reset noise   just these
    python3 tools/hwtest.py --list        what there is
        --gates      add the gate-level run: the netlist yosys makes, not the Verilog (needs yosys)
        --out FILE   the results, as JSON          --keep DIR   keep the scripts and what happened

It needs iverilog (and yosys for --gates), and the hyperion repo (tools/hw.py says where it looks).
"""

import argparse
import concurrent.futures
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'host'))
import hw  # noqa: E402
from hyperion_board import (E_CHECK, E_COMMAND, E_LENGTH, E_SHAPE, E_TIMEOUT, ECHO, LEDS, LOAD_A, LOAD_B,  # noqa: E402
                            MATMUL, OK, PING, READ, Checks, Step, answer_is, frame, matmul_steps, parse, ping_test,
                            post, rand_matrix, ref_matmul, s8, stats_step)

SIM_TIMEOUT = 1500         # seconds for one scenario's simulation
WORKERS = max(1, min(4, os.cpu_count() or 2))
LOG = print                # the Lab swaps this for its live terminal


# ── a script for the virtual board ──────────────────────────────────────────────────────────────────

class Script:
    def __init__(self, baud):
        self.baud, self.lines, self.groups, self.expected = baud, [], [], 0

    def op(self, op, a1=0, a2=0):
        self.lines.append('%d %d %d' % (op, int(a1), int(a2)))

    def mark(self, label):
        self.op(8, len(self.groups))
        self.groups.append({'label': label, 'steps': []})

    def gap(self, us):
        self.op(2, us)

    def noise(self, ns):
        self.op(3, ns)

    def send(self, steps, label=None, wait=True, chunk=0, gap_us=0, noise_every=0, noise_ns=60, timeout_us=None):
        """Send these steps one after another (without waiting in between), then wait for their answers."""
        self.mark(label or steps[0].label)
        sent = 0
        for st in steps:
            for i, b in enumerate(st.data):
                self.op(1, b)
                sent += 1
                if chunk and sent % chunk == 0 and gap_us:
                    self.gap(gap_us)                                   # the gap between two USB packets
                if noise_every and sent % noise_every == 0:
                    self.noise(noise_ns)
        self.groups[-1]['steps'] += steps
        n = sum(1 for st in steps if st.answer)
        self.expected += n
        if wait and n:
            back = sum(st.out_bytes or 6 for st in steps)
            us = timeout_us or int((sent + back) * 10e6 / self.baud * 1.5 + 3000)
            self.op(4, self.expected, us)

    def step(self, *steps, **kw):
        """Each step on its own: send it, wait for its answer, then the next (what the real host does)."""
        for st in steps:
            self.send([st], **kw)

    def text(self):
        return '\n'.join(self.lines + ['0 0 0']) + '\n'


class Result:
    """What the virtual board's output file says happened."""

    def __init__(self, path):
        self.bytes, self.marks, self.leds, self.stats = {}, {}, [], {}
        self.frame_errors, self.timeouts, self.end, mark = [], [], 0, -1
        with open(path, encoding='utf-8') as f:
            for line in f:
                p = line.split()
                if not p:
                    continue
                if p[0] == 'M':
                    mark = int(p[2])
                    self.marks[mark] = int(p[1])
                elif p[0] == 'R':
                    self.bytes.setdefault(mark, bytearray()).append(int(p[2], 16) if 'x' not in p[2] else 0)
                elif p[0] == 'F':
                    self.frame_errors.append((int(p[1]), mark))
                elif p[0] == 'T':
                    self.timeouts.append((int(p[1]), int(p[2])))
                elif p[0] == 'L':
                    self.leds.append((int(p[1]), int(p[2], 2) if set(p[2]) <= set('01') else -1))
                elif p[0] == 'X':
                    self.stats[p[1]] = int(p[2]) if p[2].lstrip('-').isdigit() else p[2]
                elif p[0] == 'D':
                    self.end = int(p[1])

    def led_at(self, t):
        v = -1
        for when, bits in self.leds:
            if when > t:
                break
            v = bits
        return v

    def leds_between(self, t0, t1):
        return [bits for when, bits in self.leds if t0 <= when <= t1] + [self.led_at(t0)]

    def window(self, mark):
        """When a group started, and when the next one did."""
        t0 = self.marks.get(mark, 0)
        later = [t for m, t in self.marks.items() if m > mark]
        return t0, min(later) if later else self.end


# ── the scenarios ───────────────────────────────────────────────────────────────────────────────────

SCENARIOS = []


def scenario(name, title, baud=2_000_000, kmax=256, host_ppm=0, clk_ppm=0, quick=True, gates=False, n=16, dsp_rows=14):
    """The Arty A7-100T's board: a 16×16 tile (n), 14 rows on multiplier blocks (dsp_rows), 100 MHz, 2 Mbaud."""
    def wrap(fn):
        SCENARIOS.append({'name': name, 'title': title, 'baud': baud, 'kmax': kmax, 'host_ppm': host_ppm,
                          'clk_ppm': clk_ppm, 'quick': quick, 'gates': gates, 'n': n, 'dsp_rows': dsp_rows, 'build': fn})
        return fn
    return wrap


@scenario('power-on', 'power comes on, and the computer says hello')
def s_power(sc, check, rng, k):
    sc.gap(150)
    sc.step(Step(PING, then=answer_is(check, 'PING just after power-on: it says HYP2, %d×%d, K up to %d, 100 MHz' % (
        k['n'], k['n'], k['kmax']), test=ping_test(k['kmax'], tile=k['n'])), out_bytes=14))
    sc.step(stats_step(check, matmuls=0, errors=0))

    def after(r):
        v = r.led_at(r.marks.get(0, 0))
        check(v >= 0 and v & 1, 'the "alive" LED is on (the LEDs: %s)' % (format(v, '06b') if v >= 0 else 'unknown'))
        check(not r.frame_errors, 'every byte the computer got was clean (%d garbled)' % len(r.frame_errors))
    return after


@scenario('matmul', 'a multiply, the way the Jetson will send it')
def s_matmul(sc, check, rng, k):
    A, B = rand_matrix(k['n'], 16, rng), rand_matrix(16, k['n'], rng)
    sc.step(*matmul_steps(check, A, B, False, None, k['kmax'], 'C = A × B', k['n']))
    sc.step(Step(READ, bytes([3, 7]), then=answer_is(check, 'the same answer read again, as int8 with ReLU', test=lambda p: (
        '' if [s8(x) for x in p] == [post(c, True, 7) for row in ref_matmul(A, B) for c in row] else 'different numbers')), out_bytes=k['n'] ** 2 + 5))
    sc.step(stats_step(check, matmuls=1, errors=0))

    def after(r):
        t0, t1 = r.window(0)
        check(any(b >= 0 and b & 4 for b in r.leds_between(t0, r.end)), 'the "computing" LED came on')
    return after


def wire_scenario(sc, check, rng, k):
    sc.step(Step(PING, then=answer_is(check, 'PING', test=ping_test(k['kmax'], tile=k['n'])), out_bytes=14))
    data = bytes(rng.randrange(256) for _ in range(64))
    sc.step(Step(ECHO, data, then=answer_is(check, 'ECHO: 64 bytes back to back, there and back',
                                              test=lambda p: '' if p == data else 'they came back different'), out_bytes=69))
    A, B = rand_matrix(k['n'], 4, rng), rand_matrix(4, k['n'], rng)
    sc.step(*matmul_steps(check, A, B, True, 6, k['kmax'], 'C = A × B', k['n']))
    sc.step(stats_step(check, matmuls=1, errors=0, link_errors=0))

    def after(r):
        check(not r.frame_errors, 'the computer got every byte clean (%d garbled)' % len(r.frame_errors))
    return after


@scenario('fast-host', 'a computer whose clock runs 3.5% fast (and a crystal 50 ppm slow)', host_ppm=35000, clk_ppm=-50)
def s_fast(sc, check, rng, k):
    return wire_scenario(sc, check, rng, k)


@scenario('slow-host', 'a computer whose clock runs 3.5% slow (and a crystal 50 ppm fast)', host_ppm=-35000, clk_ppm=50, quick=False)
def s_slow(sc, check, rng, k):
    return wire_scenario(sc, check, rng, k)


@scenario('noise', 'noise on the wire: spikes between bytes, and while it\'s quiet')
def s_noise(sc, check, rng, k):
    sc.step(Step(PING, then=answer_is(check, 'PING', test=ping_test(k['kmax'], tile=k['n'])), out_bytes=14))
    A, B = rand_matrix(k['n'], 3, rng), rand_matrix(3, k['n'], rng)
    sc.send(matmul_steps(check, A, B, False, None, k['kmax'], 'C = A × B, with a spike after every 5th byte', k['n']),
            noise_every=5, noise_ns=60)
    for ns in (40, 100, 200):                              # all shorter than half a bit (250 ns)
        sc.noise(ns)
        sc.gap(20)
    sc.step(stats_step(check, matmuls=1, errors=0, link_errors=0))

    def after(r):
        check(r.stats.get('noise', 0) >= 10, 'the board caught %s spikes as noise, and threw them away' % r.stats.get('noise', '?'))
        check(r.stats.get('frame_errors', 1) == 0, 'no garbled bytes (%s)' % r.stats.get('frame_errors', '?'))
    return after


@scenario('reset', 'the reset button, pressed in the middle of a command (it bounces)')
def s_reset(sc, check, rng, k):
    sc.step(Step(PING, then=answer_is(check, 'PING', test=ping_test(k['kmax'], tile=k['n'])), out_bytes=14))
    A, B = rand_matrix(k['n'], 2, rng), rand_matrix(2, k['n'], rng)
    sc.step(*matmul_steps(check, A, B, False, None, k['kmax'], 'a multiply before the reset', k['n']))
    half = frame(LOAD_A, bytes(rng.randrange(256) for _ in range(64)))[:30]
    sc.step(Step(LOAD_A, raw=half, label='half a LOAD_A', answer=False))
    sc.mark('reset pressed')
    sc.op(5, 300, 4)                                       # held for 300 µs, bouncing 4 times each way
    sc.op(6)
    sc.gap(200)
    sc.step(stats_step(check, matmuls=0, errors=0))
    sc.step(Step(PING, then=answer_is(check, 'PING after the reset', test=ping_test(k['kmax'], tile=k['n'])), out_bytes=14))
    A, B = rand_matrix(k['n'], 5, rng), rand_matrix(5, k['n'], rng)
    sc.step(*matmul_steps(check, A, B, False, None, k['kmax'], 'a multiply after the reset', k['n']))

    def after(r):
        check(not r.timeouts, 'every answer that should come, came')
    return after


@scenario('stuck', 'a program that stops halfway through a command')
def s_stuck(sc, check, rng, k):
    half = frame(LOAD_A, bytes(64))[:20]
    sc.step(Step(LOAD_A, raw=half, label='half a LOAD_A', then=answer_is(
        check, 'after 2 ms of nothing, Hyperion gives up on it: E5', E_TIMEOUT), out_bytes=5), timeout_us=6000)
    sc.step(Step(PING, then=answer_is(check, 'PING: ready for the next command', test=ping_test(k['kmax'], tile=k['n'])), out_bytes=14))
    sc.step(Step(MATMUL, then=answer_is(check, 'the half-loaded A was thrown away: MATMUL → E4', E_SHAPE), out_bytes=5))
    sc.step(stats_step(check, matmuls=0, errors=2))


@scenario('bad-frames', 'every mistake a computer can make, and junk on the wire')
def s_bad(sc, check, rng, k):
    sc.step(Step(0, raw=b'\x00\xff\x13\x5a\x37', label='junk', answer=False))
    bad = bytearray(frame(ECHO, b'\x11\x22'))
    bad[-1] ^= 0x40
    sc.step(Step(ECHO, raw=bad, label='a wrong check byte', then=answer_is(check, 'a wrong check byte → E1', E_CHECK), out_bytes=5))
    sc.step(Step(0x77, then=answer_is(check, 'an unknown command → E2', E_COMMAND), out_bytes=5))
    sc.step(Step(LOAD_A, b'\x01\x02\x03', then=answer_is(check, 'LOAD_A with 3 bytes → E3', E_LENGTH), out_bytes=5))
    sc.step(Step(PING, b'\x00', then=answer_is(check, 'PING with a payload → E3', E_LENGTH), out_bytes=5))
    T = k['n']
    sc.step(Step(LOAD_A, bytes(T * 4), then=answer_is(check, 'LOAD_A, K = 4'), out_bytes=7),
            Step(LOAD_B, bytes(T * 5), then=answer_is(check, 'LOAD_B, K = 5'), out_bytes=7))
    sc.step(Step(MATMUL, then=answer_is(check, 'A is %d×4, B is 5×%d: MATMUL → E4' % (T, T), E_SHAPE), out_bytes=5))
    sc.step(Step(PING, then=answer_is(check, 'PING: fine after all that', test=ping_test(k['kmax'], tile=k['n'])), out_bytes=14))
    sc.step(stats_step(check, matmuls=0, errors=5))


@scenario('pipelined', 'the next commands sent before the answers come back (the FIFO holds them)')
def s_pipe(sc, check, rng, k):
    steps = []
    for K in (32, 32):
        A, B = rand_matrix(k['n'], K, rng), rand_matrix(K, k['n'], rng)
        steps += matmul_steps(check, A, B, False, None, k['kmax'], 'C = A × B, K = %d, all sent at once' % K, k['n'])
    steps.append(stats_step(check, matmuls=2, errors=0, link_errors=0))
    sc.send(steps, label='nine commands, one after another')

    def after(r):
        peak = r.stats.get('fifo_peak', 0)
        check(peak > 100, 'up to %s bytes waited in the FIFO while Hyperion was busy answering, none lost' % peak)
    return after


@scenario('lights', 'the LEDs: the computer takes them over, then the user button')
def s_lights(sc, check, rng, k):
    sc.step(Step(LEDS, b'\xaa', then=answer_is(check, 'LEDS 101010'), out_bytes=5))
    sc.step(Step(LEDS, b'\x00', then=answer_is(check, 'LEDS off: back to normal'), out_bytes=5))
    for i in range(3):
        A, B = rand_matrix(k['n'], 1, rng), rand_matrix(1, k['n'], rng)
        sc.step(*matmul_steps(check, A, B, False, None, k['kmax'], 'multiply %d' % (i + 1), k['n']))
    sc.mark('user button')
    sc.op(7, 400, 2)
    sc.mark('let go')
    sc.gap(200)

    def after(r):
        t0, t1 = r.window(0)
        check(r.led_at(t1) == 0b101010, 'the LEDs showed 101010 (%s)' % format(max(r.led_at(t1), 0), '06b'))
        t2, t3 = r.window(1)
        check(r.led_at(t3) != 0b101010, 'LEDS off gave them back')
        u0, u1 = r.window(len(r.marks) - 2)
        held = r.leds_between(u0, u1)
        check(3 in held, 'holding the user button shows 3 multiplies: 000011 (%s)' % ', '.join(format(b, '06b') for b in held if b >= 0))
    return after


@scenario('biggest', 'the biggest multiply there is: 16×256 × 256×16, 65,536 multiply-adds', quick=False)
def s_big(sc, check, rng, k):
    K = k['kmax']
    A, B = rand_matrix(k['n'], K, rng), rand_matrix(K, k['n'], rng)
    sc.step(*matmul_steps(check, A, B, False, None, k['kmax'], 'C = A × B, K = %d' % K, k['n']))
    want = [post(c, True, 10) for row in ref_matmul(A, B) for c in row]
    sc.step(Step(READ, bytes([3, 10]), then=answer_is(check, 'read again: ReLU, shift 10, int8', test=lambda p: (
        '' if [s8(x) for x in p] == want else '%d numbers different' % sum(1 for a, b in zip(p, want) if s8(a) != b))), out_bytes=k['n'] ** 2 + 5))
    sc.step(stats_step(check, matmuls=1, errors=0, link_errors=0))


@scenario('tiled', 'a 20×40 × 40×20 product in 16×16 tiles, K in pieces (a board built with K up to 32)',
          kmax=32, quick=False)
def s_tiled(sc, check, rng, k):
    A, B = rand_matrix(20, 40, rng), rand_matrix(40, 20, rng)
    sc.step(*matmul_steps(check, A, B, True, 9, k['kmax'], 'C = A × B', k['n']))


@scenario('gates', 'the gate-level netlist (what yosys made), with a 4×4 tile so it\'s quick', kmax=16, quick=False, gates=True,
          n=4, dsp_rows=2)
def s_gates(sc, check, rng, k):
    sc.step(Step(PING, then=answer_is(check, 'PING', test=ping_test(k['kmax'], tile=k['n'])), out_bytes=14))
    A, B = rand_matrix(k['n'], 4, rng), rand_matrix(4, k['n'], rng)
    sc.step(*matmul_steps(check, A, B, True, 5, k['kmax'], 'C = A × B', k['n']))
    sc.step(stats_step(check, matmuls=1, errors=0, link_errors=0))


# ── building and running ────────────────────────────────────────────────────────────────────────────

_compiled, _lock = {}, threading.Lock()


def run_tool(args, timeout, cwd=None):
    t0 = time.time()
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return p.returncode, (p.stdout or '') + (p.stderr or ''), time.time() - t0
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode('utf-8', 'replace') if isinstance(e.stdout, bytes) else (e.stdout or '')
        return None, out, time.time() - t0
    except OSError as e:
        return 127, str(e), time.time() - t0


def board_files():
    return [os.path.join(hw.HW, 'sim', 'board_sim_top.v')] + hw.rtl_files() + hw.core_files()


def build(work, sc):
    """Compile the virtual board for this scenario's settings (once per kind of board)."""
    key = (sc['baud'], sc['kmax'], sc['gates'], sc['n'], sc['dsp_rows'])
    with _lock:
        if key in _compiled:
            return _compiled[key]
        ev = threading.Event()
        _compiled[key] = ev
    params = ['-Pboard_tb.BAUD=%d' % sc['baud'], '-Pboard_tb.KMAX=%d' % sc['kmax'],
              '-Pboard_tb.N=%d' % sc['n'], '-Pboard_tb.DSP_ROWS=%d' % sc['dsp_rows']]
    tag = '%d_%d_%dx%d' % (sc['baud'], sc['kmax'], sc['n'], sc['n'])
    out = os.path.join(work, 'board_%s%s.vvp' % (tag, '_gates' if sc['gates'] else ''))
    files = [os.path.join(hw.HW, 'sim', 'board_tb.v')]
    if sc['gates']:
        net = os.path.join(work, 'gates_%s.v' % tag)
        script = ('read_verilog %s; chparam -set BAUD %d -set KMAX %d -set N %d -set DSP_ROWS %d hyperion_board_sim; '
                  'synth -flatten -top hyperion_board_sim; delete t:$scopeinfo; opt_clean; write_verilog -noattr %s') % (
            ' '.join(board_files()), sc['baud'], sc['kmax'], sc['n'], sc['dsp_rows'], net)
        code, text, _ = run_tool(['yosys', '-q', '-p', script], SIM_TIMEOUT)
        if code != 0:
            ev.result = (None, 'yosys couldn\'t make the netlist:\n' + text[-1500:])
            ev.set()
            return ev
        code2, datdir, _ = run_tool(['yosys-config', '--datdir'], 30)
        lib = datdir.strip()
        files += ['-DGATES', net, os.path.join(lib, 'simcells.v'), os.path.join(lib, 'simlib.v')]
    else:
        files += board_files()
    code, text, _ = run_tool(['iverilog', '-o', out, '-s', 'board_tb'] + params + files, SIM_TIMEOUT)
    ev.result = (out if code == 0 else None, text)
    ev.set()
    return ev


def run_scenario(sc, work, keep=None):
    t0 = time.time()
    check = Checks()
    rng = random.Random(zlib.crc32(sc['name'].encode()))
    script = Script(sc['baud'])
    after = sc['build'](script, check, rng, sc)
    res = {'name': sc['name'], 'title': sc['title'], 'baud': sc['baud'], 'kmax': sc['kmax'], 'gates': sc['gates'], 'n': sc['n'],
           'host_ppm': sc['host_ppm'], 'clk_ppm': sc['clk_ppm'], 'ok': False}
    ev = build(work, sc)
    ev.wait()
    vvp, text = ev.result
    if not vvp:
        res.update(why='the virtual board didn\'t compile', tail=text[-2000:], seconds=round(time.time() - t0, 1))
        return res
    base = os.path.join(keep or work, sc['name'])
    with open(base + '.script', 'w', encoding='utf-8') as f:
        f.write(script.text())
    out_path = base + '.out'
    code, text, secs = run_tool(['vvp', '-n', vvp, '+script=' + base + '.script', '+out=' + out_path,
                                 '+host_ppm=%d' % sc['host_ppm'], '+clk_ppm=%d' % sc['clk_ppm']], SIM_TIMEOUT)
    res['seconds'] = round(time.time() - t0, 1)
    if code is None:
        res.update(why='the simulation ran out of time (%d s)' % SIM_TIMEOUT, tail=text[-2000:])
        return res
    if not os.path.exists(out_path):
        res.update(why='the simulation stopped without writing anything', tail=text[-2000:])
        return res
    r = Result(out_path)
    if not r.end:
        res.update(why='the simulation stopped before the end of the script', tail=text[-2000:])
    # hand every answer to the step that asked for it
    for m, g in enumerate(script.groups):
        answers, junk = parse(bytes(r.bytes.get(m, b'')))
        waiting = [st for st in g['steps'] if st.answer]
        for i, st in enumerate(waiting):
            try:
                st.done(answers[i] if i < len(answers) else None)
            except Exception as e:  # noqa: BLE001 (a check that crashes is a failed check, not a crashed test)
                check(False, '%s: %s' % (st.label, e))
        if len(answers) > len(waiting):
            check(False, '%s: %d answers nobody asked for' % (g['label'], len(answers) - len(waiting)))
    if after:
        try:
            after(r)
        except Exception as e:  # noqa: BLE001
            check(False, 'the after-checks crashed: %s' % e)
    res['checks'] = [[ok, t] for ok, t in check.results]
    res['stats'] = r.stats
    res['sim_us'] = round(r.end / 1000) if r.end else None
    res['ok'] = bool(check.results) and not check.failed and not res.get('why')
    if not res['ok'] and not res.get('why'):
        res['why'] = check.failed[0] if check.failed else 'nothing was checked'
    return res


def line_for(res):
    if res['ok']:
        took = (' · %s ms of board time' % format(res['sim_us'] / 1000.0, '.1f')) if res.get('sim_us') else ''
        return '✓ virtual board: %s — %d checks%s' % (res['name'], len(res.get('checks', [])), took)
    return '✗ virtual board: %s — %s' % (res['name'], res.get('why', 'failed'))


def run(names=None, quick=False, gates=False, keep=None, log=None):
    """Run scenarios side by side. Returns the results (and sends a line for each to log)."""
    log = log or LOG
    pick = [s for s in SCENARIOS if (names and s['name'] in names) or
            (not names and (not quick or s['quick']) and (gates or not s['gates']))]
    work = tempfile.mkdtemp(prefix='hyperion_vboard_')
    if keep:
        os.makedirs(keep, exist_ok=True)
    started = time.time()
    tools = {'iverilog': hw.first_line(['iverilog', '-V'])}
    if any(s['gates'] for s in pick):
        tools['yosys'] = hw.first_line(['yosys', '-V'])
    log('virtual board: %d scenarios, %d at a time…' % (len(pick), WORKERS))
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            jobs = [pool.submit(run_scenario, s, work, keep) for s in pick]
            for j in concurrent.futures.as_completed(jobs):
                res = j.result()
                log(line_for(res))
                for ok, t in res.get('checks', []):
                    if not ok:
                        log('    ✗ ' + t)
            results = [j.result() for j in jobs]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    out = {'scenarios': results, 'tools': tools, 'seconds': round(time.time() - started, 1),
           'ok': bool(results) and all(r['ok'] for r in results)}
    out['text'] = as_text(out)
    return out


def as_text(out):
    lines = ['──── the virtual board: %d of %d scenarios passed ────' % (
        sum(1 for r in out['scenarios'] if r['ok']), len(out['scenarios']))]
    for r in out['scenarios']:
        wire = '%s baud' % format(r['baud'], ',')
        if r['host_ppm']:
            wire += ', computer %+.1f%%' % (r['host_ppm'] / 10000.0)
        lines.append('%s %s — %s (%s%s)' % ('✓' if r['ok'] else '✗', r['name'], r['title'], wire, ', gate level' if r['gates'] else ''))
        for ok, t in r.get('checks', []):
            lines.append('    %s %s' % ('✓' if ok else '✗', t))
        if not r['ok'] and r.get('why'):
            lines.append('    → ' + r['why'])
            if r.get('tail'):
                lines += ['      ' + x for x in r['tail'].strip().splitlines()[-10:]]
    return '\n'.join(lines)


def main(argv):
    ap = argparse.ArgumentParser(description='The virtual board test: Hyperion on a Tang Nano 20K, in simulation.')
    ap.add_argument('names', nargs='*', help='just these scenarios')
    ap.add_argument('--quick', action='store_true', help='just the quicker scenarios')
    ap.add_argument('--gates', action='store_true', help='add the gate-level run (needs yosys)')
    ap.add_argument('--list', action='store_true', help='list the scenarios')
    ap.add_argument('--out', help='write the results here (JSON)')
    ap.add_argument('--keep', help='keep each scenario\'s script and what happened, in this folder')
    a = ap.parse_args(argv)
    if a.list:
        for s in SCENARIOS:
            print('%-11s %s%s' % (s['name'], s['title'], '' if s['quick'] else '  (not in --quick)'))
        return 0
    unknown = [n for n in a.names if n not in {s['name'] for s in SCENARIOS}]
    if unknown:
        print('no scenario called: ' + ', '.join(unknown) + ' (--list shows them)')
        return 1
    hw.need_core()
    if not shutil.which('iverilog'):
        print('iverilog isn\'t installed: sudo apt-get install -y iverilog')
        return 1
    out = run(a.names, a.quick, a.gates, a.keep, log=lambda line: print(line, flush=True))
    print()
    print(out['text'])
    print()
    print('Hyperion virtual board working!' if out['ok'] else 'the virtual board found problems')
    if a.out:
        with open(a.out, 'w', encoding='utf-8') as f:
            json.dump(out, f)
    return 0 if out['ok'] else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

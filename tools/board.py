#!/usr/bin/env python3
"""
Hyperion board check: does it fit on a real FPGA board, how fast can it run, and does it still work?

The main board: an Arty A7-100T (AMD Artix-7 XC7A100T, 100 MHz). Its bitstream needs AMD's Vivado, so
here it's synthesized for its chip (yosys synth_xilinx): how much of the chip Hyperion needs.
The open-tools check: Hyperion placed and routed for a ULX3S 85F (Lattice ECP5, 25 MHz) with yosys,
nextpnr-ecp5 and ecppack, all from the OSS CAD Suite: proof it fits a real chip and how fast it can run.
GitHub's Tests run does that on every push; the Lab's board check skips it (it takes half an hour).
GitHub installs them (.github/workflows/tests.yml and lab-board.yml); a Codespace usually doesn't have them.
The chip itself (the Hyperion TPU) comes from the hyperion repo: tools/hw.py says where it looks.

    python3 tools/board.py                 # build Hyperion for the board, check each part, run the virtual board
    python3 tools/board.py --build-only    # just the board build (and the bitstream)
    python3 tools/board.py --job job.json  # for the Lab: the job's changes in place (in both repos), then all of it

        --out board.json   the results, as JSON
        --dir DIR          where the build goes; the bitstream is DIR/hyperion_ulx3s.bit
        --no-virtual       skip the virtual board

Three kinds of answer:

    the board build    boards/ulx3s/hyperion_ulx3s.v, placed and routed for the real chip with
                       the real pins. Exact: it fits or it doesn't, and the fastest clock it can take.
                       It also makes the bitstream, the file you load onto the board.
    fit estimates      each part on its own, synthesized for this chip but not placed and routed.
                       A good guess at how much of the chip a part needs.
    the virtual board  tools/hwtest.py --quick: the board in simulation, with a computer talking to it
                       over a messy wire, buttons that bounce, and LEDs being watched.
"""

import argparse
import concurrent.futures
import json
import os
import shutil
import sys
import tempfile
import time

import re

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hw  # noqa: E402
lab = hw.lab()   # the hyperion repo's Lab helpers: the same test list, file handling and live terminal
import hwtest  # noqa: E402

HW = hw.HW
HW_PATH = re.compile(r'(rtl|sim|boards/[a-z0-9_]{1,40})/[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}\.(v|lpf|xdc)')
BOARD = {
    'name': 'ULX3S 85F',
    'chip': 'LFE5U-85F-6BG381C',
    'clock_mhz': 25,               # the crystal's 25 MHz
    'tile': 16,                    # 16×16: 256 multiply-adds every clock
    'top': 'hyperion_ulx3s',
    'source': 'boards/ulx3s/hyperion_ulx3s.v',
    'pins': 'boards/ulx3s/ulx3s_v20.lpf',
    'bitstream': 'hyperion_ulx3s.bit',
}
# the second board: an estimate of how much of it Hyperion needs (its bitstream needs Vivado)
ARTY = {
    'name': 'Arty A7-100T',
    'chip': 'XC7A100T-1CSG324C',
    'clock_mhz': 100,
    'top': 'hyperion_arty_a7',
    'source': 'boards/arty_a7/hyperion_arty_a7.v',
    'capacity': {'logic': 63400, 'ff': 126800, 'bsram': 135, 'dsp': 240},
}
# the board's own parts, each checked on its own (name, top module, files), set up the way the ULX3S has them
PARTS = [
    ('Hyperion tile (16×16 multiply-adds)', 'hyperion_tile', ['core:hyperion_tile.v']),
    ('Hyperion TPU (the tile + memory + commands)', 'hyperion_tpu', ['core:hyperion_tile.v', 'core:hyperion_tpu.v']),
    ('serial port receiver', 'hb_uart_rx', ['rtl/hb_uart.v']),
    ('FIFO (2 KB)', 'hb_fifo', ['rtl/hb_fifo.v']),
]
PART_PARAMS = {'hyperion_tile': {'N': 16, 'DSP_ROWS': 9}, 'hyperion_tpu': {'N': 16, 'DSP_ROWS': 9}, 'hb_fifo': {'DEPTH': 2048},
               'hb_uart_rx': {'CLKS_PER_BIT': 50}}
CAPACITY = {'logic': 83640, 'ff': 83640, 'bsram': 208, 'dsp': 156}
LABELS = {'logic': 'logic (LUT4)', 'ff': 'flip-flops', 'bsram': 'block RAM (18 Kb)', 'dsp': 'multipliers (18×18)'}
BUILD_TIMEOUT = 2700
FIT_TIMEOUT = 600
FIT_BUDGET = 1400      # seconds: after this, parts that haven't started are skipped
WORKERS = max(1, min(4, os.cpu_count() or 2))

# What each ECP5 cell yosys makes uses up. A CCU2C (two bits of an adder) takes 2 LUT spots; LUT RAM takes 4.
LOGIC_CELLS = {'LUT4': 1, 'CCU2C': 2, 'TRELLIS_DPR16X4': 4, 'DPR16X4C': 4}
FF_CELLS = {'TRELLIS_FF'}
BSRAM_CELLS = {'DP16KD': 1, 'PDPW16KD': 1}
DSP_CELLS = {'MULT18X18D': 1}
# the same for the Arty's Xilinx 7-series cells (a LUT6 is one "logic" there; RAMB18 is half a RAMB36)
X7_LOGIC = {'LUT1': 1, 'LUT2': 1, 'LUT3': 1, 'LUT4': 1, 'LUT5': 1, 'LUT6': 1, 'LUT6_2': 1,
            'RAM32M': 4, 'RAM64M': 4, 'RAM32X1D': 2, 'RAM64X1D': 2, 'RAM128X1D': 4, 'SRL16E': 1, 'SRLC32E': 1}
X7_BSRAM = {'RAMB36E1': 1, 'RAMB18E1': 0.5}
# nextpnr's names for the chip's parts, in words
BEL_NAMES = {'TRELLIS_COMB': 'logic (LUT4)', 'TRELLIS_FF': 'flip-flops', 'TRELLIS_SLICE': 'slices (2 LUT4s each)',
             'TRELLIS_RAMW': 'LUT RAM', 'DP16KD': 'block RAM (18 Kb)', 'MULT18X18D': 'multipliers (18×18)',
             'ALU54B': 'wide adders', 'TRELLIS_IO': 'pins', 'EHXPLLL': 'clock makers (PLL)', 'DCCA': 'clock lines'}
# the order they're listed in; everything else nextpnr counts (GND, VCC, the wide multiplexers...) is left out
BEL_ORDER = list(BEL_NAMES)


def version(args):
    return lab.first_line(args)


def tools():
    return {'yosys': version(['yosys', '-V']), 'nextpnr': version(['nextpnr-ecp5', '--version'])}


def have_tools():
    return all(shutil.which(t) for t in ('yosys', 'nextpnr-ecp5', 'ecppack'))


def part_files(files):
    core = hw.need_core()
    return [os.path.join(core, 'verilog', f[5:]) if f.startswith('core:') else os.path.join(HW, f) for f in files]


# ── how much of the chip ────────────────────────────────────────────────────────────────────────────

def use_of(by_type, x7=False):
    """yosys's cell counts for an ECP5 netlist (or, with x7=True, a Xilinx 7-series one) → how much of each
    kind of resource it uses."""
    use = {'logic': 0, 'ff': 0, 'bsram': 0, 'dsp': 0}
    for cell, n in by_type.items():
        cell = cell.lstrip('\\$')
        if x7:
            if cell in X7_LOGIC:
                use['logic'] += X7_LOGIC[cell] * n
            elif cell.startswith('FD'):
                use['ff'] += n
            elif cell in X7_BSRAM:
                use['bsram'] += X7_BSRAM[cell] * n
            elif cell.startswith('DSP48'):
                use['dsp'] += n
        elif cell in LOGIC_CELLS:
            use['logic'] += LOGIC_CELLS[cell] * n
        elif cell in FF_CELLS or cell.startswith('FD1'):
            use['ff'] += n
        elif cell in BSRAM_CELLS:
            use['bsram'] += BSRAM_CELLS[cell] * n
        elif cell in DSP_CELLS:
            use['dsp'] += DSP_CELLS[cell] * n
    use['bsram'] = round(use['bsram'], 1)
    return use


def judge(use, capacity=None):
    """Percent of the board for each resource, and a verdict: fits, tight or too big."""
    capacity = capacity or CAPACITY
    pct = {k: round(100.0 * use[k] / capacity[k], 1) for k in capacity}
    worst = max(pct.values()) if pct else 0
    verdict = 'fits' if worst <= 80 else 'tight' if worst <= 100 else 'too big'
    return pct, verdict, worst


def stat_counts(path):
    """The cell counts from yosys's "stat -json" file."""
    with open(path, encoding='utf-8') as f:
        st = json.load(f)
    design = st.get('design') or {}
    if design.get('num_cells_by_type'):
        return design['num_cells_by_type']
    total = {}
    for mod in (st.get('modules') or {}).values():
        for cell, n in (mod.get('num_cells_by_type') or {}).items():
            total[cell] = total.get(cell, 0) + n
    return total


def synth_script(files, top, work, json_out=None, params=None, x7=False):
    stat = os.path.join(work, 'stat.json')
    chparam = ''
    if params:
        chparam = 'chparam %s %s; ' % (' '.join('-set %s %d' % kv for kv in sorted(params.items())), top)
    synth = 'synth_xilinx -family xc7 -top %s' % top if x7 else 'synth_ecp5 -top %s' % top
    s = 'read_verilog %s; %s%s%s; tee -q -o %s stat -json' % (
        ' '.join(files), chparam, synth, (' -json ' + json_out) if json_out else '', stat)
    return s, stat


def fit(name, top, files, deadline):
    """Synthesize one part for the ULX3S's ECP5 and say how much of the chip it needs."""
    base = {'name': name, 'top': top, 'files': [hw.rel(f) for f in files]}
    if time.time() > deadline:
        return dict(base, ok=False, why='skipped: the board check ran out of time', seconds=0)
    work = tempfile.mkdtemp(prefix='hyperion_fit_')
    try:
        script, stat = synth_script(files, top, work, params=PART_PARAMS.get(top))
        code, out, secs = lab.run(['yosys', '-q', '-p', script], FIT_TIMEOUT)
        if code != 0 or not os.path.exists(stat):
            why = 'ran out of time (%d s)' % FIT_TIMEOUT if code is None else 'yosys stopped with an error'
            return dict(base, ok=False, why=why, seconds=secs, problems=lab.problems(out), tail=lab.tail(out))
        cells = stat_counts(stat)
        use = use_of(cells)
        pct, verdict, worst = judge(use)
        over = [k for k in ('logic', 'ff', 'bsram', 'dsp') if pct[k] > 100]
        return dict(base, ok=True, use=use, pct=pct, verdict=verdict, worst=worst, over=over, seconds=secs)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ── the real build ──────────────────────────────────────────────────────────────────────────────────

def board_files():
    return hw.core_files() + hw.rtl_files() + [os.path.join(HW, BOARD['source'])]


def build(out_dir):
    """Synthesize, place and route Hyperion for the board, and make the bitstream."""
    os.makedirs(out_dir, exist_ok=True)
    files = board_files()
    res = {'top': BOARD['top'], 'files': [hw.rel(f) for f in files], 'ok': False, 'fits': False}
    t0 = time.time()
    netlist = os.path.join(out_dir, 'hyperion_synth.json')
    routed = os.path.join(out_dir, 'hyperion_routed.config')
    report = os.path.join(out_dir, 'nextpnr_report.json')
    bit = os.path.join(out_dir, BOARD['bitstream'])
    script, stat = synth_script(files, BOARD['top'], out_dir, json_out=netlist)
    code, out, _ = lab.run(['yosys', '-q', '-l', os.path.join(out_dir, 'yosys.log'), '-p', script], BUILD_TIMEOUT)
    if code != 0 or not os.path.exists(netlist):
        res.update(step='synthesis', why='yosys stopped with an error' if code else 'synthesis ran out of time',
                   problems=lab.problems(out), tail=lab.tail(out), seconds=round(time.time() - t0, 1))
        return res
    try:
        res['synth_use'] = use_of(stat_counts(stat))
    except (OSError, ValueError):
        pass
    code, out, _ = lab.run(['nextpnr-ecp5', '--85k', '--package', 'CABGA381', '--speed', '6', '--json', netlist,
                            '--lpf', os.path.join(HW, BOARD['pins']), '--textcfg', routed,
                            '--freq', str(BOARD['clock_mhz']), '--report', report, '--seed', '1', '--router', 'router2'], BUILD_TIMEOUT)
    with open(os.path.join(out_dir, 'nextpnr.log'), 'w', encoding='utf-8') as f:
        f.write(out)
    res['critical_path'] = critical_path(out)
    rep = {}
    try:
        with open(report, encoding='utf-8') as f:
            rep = json.load(f)
    except (OSError, ValueError):
        pass
    util = rep.get('utilization') or {}
    res['utilization'] = [{'name': k, 'label': BEL_NAMES[k], 'used': util[k].get('used', 0), 'available': util[k].get('available', 0)}
                          for k in BEL_ORDER if isinstance(util.get(k), dict) and (util[k].get('used') or k in ('TRELLIS_COMB', 'TRELLIS_FF', 'DP16KD', 'MULT18X18D'))]
    clocks = []
    for net, v in (rep.get('fmax') or {}).items():
        if isinstance(v, dict) and v.get('achieved'):
            clocks.append({'net': net, 'mhz': round(float(v['achieved']), 1), 'wanted': round(float(v.get('constraint') or BOARD['clock_mhz']), 1)})
    res['clocks'] = clocks
    if clocks:
        res['fmax_mhz'] = min(c['mhz'] for c in clocks)
        res['fast_enough'] = all(c['mhz'] >= c['wanted'] for c in clocks)
    if code != 0 or not os.path.exists(routed):
        over = [u for u in res['utilization'] if u['available'] and u['used'] > u['available']]
        why = 'too big for the chip' if over else 'place and route failed' if code else 'place and route ran out of time'
        res.update(step='place and route', why=why, problems=lab.problems(out), tail=lab.tail(out), seconds=round(time.time() - t0, 1))
        return res
    res['fits'] = True
    code, out, _ = lab.run(['ecppack', '--compress', routed, bit], 300)
    if code != 0 or not os.path.exists(bit):
        res.update(step='bitstream', why='ecppack couldn\'t make the bitstream', problems=lab.problems(out), tail=lab.tail(out),
                   seconds=round(time.time() - t0, 1))
        return res
    res.update(ok=True, bitstream=BOARD['bitstream'], bitstream_bytes=os.path.getsize(bit), seconds=round(time.time() - t0, 1))
    return res


def critical_path(log):
    """The slowest path nextpnr found, in a few lines: where it starts, the nets it goes through, how long."""
    lines = log.splitlines()
    at = next((i for i, line in enumerate(lines) if 'Critical path report for clock' in line), None)
    if at is None:
        return []
    keep = []
    for line in lines[at + 1:at + 120]:
        text = re.sub(r'^Info:\s*', '', line).strip()
        if not text or text.startswith('Critical path report') or text.startswith('Max frequency'):
            if keep:
                break
            continue
        if text.startswith('Source') or ' Net ' in ' ' + text or text.endswith('routing') or 'Sink' in text:
            keep.append(re.sub(r'\s+', ' ', text)[:160])
    if len(keep) > 16:
        keep = keep[:8] + ['…'] + keep[-7:]
    return keep


def arty_fit(deadline):
    """The whole of Hyperion on the second board, the Arty A7-100T: synthesized for its Artix-7 (an estimate:
    placing, routing and the bitstream are Vivado's job there)."""
    files = hw.core_files() + hw.rtl_files() + [os.path.join(HW, ARTY['source'])]
    base = {'name': 'the whole board on an %s (%s, %d MHz)' % (ARTY['name'], ARTY['chip'], ARTY['clock_mhz']),
            'top': ARTY['top'], 'files': [hw.rel(f) for f in files]}
    if time.time() > deadline:
        return dict(base, ok=False, why='skipped: the board check ran out of time', seconds=0)
    work = tempfile.mkdtemp(prefix='hyperion_arty_')
    try:
        script, stat = synth_script(files, ARTY['top'], work, x7=True)
        code, out, secs = lab.run(['yosys', '-q', '-p', script], FIT_TIMEOUT)
        if code != 0 or not os.path.exists(stat):
            why = 'ran out of time (%d s)' % FIT_TIMEOUT if code is None else 'yosys stopped with an error'
            return dict(base, ok=False, why=why, seconds=secs, problems=lab.problems(out), tail=lab.tail(out))
        use = use_of(stat_counts(stat), x7=True)
        pct, verdict, worst = judge(use, ARTY['capacity'])
        over = [k for k in ('logic', 'ff', 'bsram', 'dsp') if pct[k] > 100]
        return dict(base, ok=True, use=use, pct=pct, verdict=verdict, worst=worst, over=over, seconds=secs,
                    capacity=ARTY['capacity'])
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ── which parts to check ────────────────────────────────────────────────────────────────────────────

def parts_for(which, changed, names=None):
    """[(name, top, files)] for the fit estimates: the board's own parts, and any chip part the job
    changed (or named). changed: the chip files the job changed (paths in the hyperion repo)."""
    pick = [(name, top, part_files(files)) for name, top, files in PARTS]
    have = {top for _, top, _ in pick}
    core = hw.need_core()
    tests = lab.load_tests()
    touched = {c['path'] for c in changed}
    for t in tests:
        if t['top'] == '-' or t['top'] in have:
            continue
        if (t['name'] in names) if names else (touched & set(t['files'])):
            pick.append((t['name'], t['top'], [os.path.join(core, f) for f in t['files'] if not f.startswith('simulation/')]))
            have.add(t['top'])
    covered = {f for t in tests for f in t['files']}
    index = lab.module_index()
    for c in changed:
        if c['path'] in covered or not c['path'].startswith('verilog/'):
            continue
        files = [os.path.join(core, f) for f in lab.needed_files(c['path'], index)]
        mods = lab.modules_in(c['path'])
        used_here = set().union(*mods.values()) if mods else set()
        for top in [m for m in mods if m not in used_here and m not in have][:3]:
            pick.append((c['path'].split('/', 1)[1] + ' — ' + top, top, files))
    return pick


def apply_hw_files(files):
    """Put a Lab job's hyperion-hardware files in place (rtl/, sim/ and boards/ only)."""
    changed = []
    for f in files:
        path, content = str(f.get('path', '')).strip(), f.get('content', '')
        if not HW_PATH.fullmatch(path) or '..' in path:
            raise ValueError('not a hyperion-hardware file: %r (use rtl/NAME.v, sim/NAME.v, or boards/BOARD/NAME.v, .lpf or .xdc)' % path)
        if not isinstance(content, str):
            raise ValueError('%s has no text' % path)
        full = os.path.join(HW, path)
        existed = os.path.exists(full)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if not content.endswith('\n'):
            content += '\n'
        with open(full, 'w', encoding='utf-8') as fh:
            fh.write(content)
        changed.append({'path': path, 'repo': 'hardware', 'new': not existed, 'lines': content.count('\n')})
    return changed


def part_line(p):
    if not p.get('ok'):
        return '? %s — %s' % (p['name'], p.get('why', 'failed'))
    mark = {'fits': '✓', 'tight': '~', 'too big': '✗'}[p['verdict']]
    return '%s fit: %s — %s (worst: %s%%)' % (mark, p['name'], p['verdict'], p['worst'])


def build_line(b):
    if b.get('ok'):
        return '✓ board build: fits · runs at up to %s MHz · bitstream made' % b.get('fmax_mhz', '?')
    if b.get('fits'):
        return '~ board build: fits, but %s' % b.get('why', 'the bitstream failed')
    return '✗ board build: %s (at %s)' % (b.get('why', 'failed'), b.get('step', '?'))


def check(which='all', changed=None, out_dir=None, build_only=False, names=None, virtual=True, hw_changed=None, pnr=True):
    started = time.time()
    out_dir = out_dir or tempfile.mkdtemp(prefix='hyperion_board_')
    res = {'board': BOARD['name'], 'chip': BOARD['chip'], 'clock_mhz': BOARD['clock_mhz'], 'capacity': CAPACITY,
           'labels': LABELS, 'started': time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(started)), 'parts': [],
           'core_commit': hw.first_line(['git', '-C', hw.need_core(), 'rev-parse', '--short', 'HEAD']),
           'hw_commit': hw.first_line(['git', '-C', HW, 'rev-parse', '--short', 'HEAD']),
           'hw_commit_full': hw.first_line(['git', '-C', HW, 'rev-parse', 'HEAD']),     # the Lab saves a board change from here
           'changed': (changed or []) + (hw_changed or [])}
    if not have_tools():
        res['error'] = 'The board tools (yosys, nextpnr-ecp5, ecppack) aren\'t installed here. GitHub installs them for the Lab.'
        res['text'] = board_text(res)
        lab.LOG('ERROR: ' + res['error'])
        return res
    res['tools'] = tools()
    try:
        parts = [] if build_only else parts_for(which, changed or [], names)
    except RuntimeError as e:
        parts, res['error'] = [], str(e)
    lab.LOG('tools ready: %s · %s' % (res['tools']['yosys'], res['tools']['nextpnr']))
    lab.LOG('building Hyperion for the %s%s…' % (BOARD['name'], (' and checking %d parts' % len(parts)) if parts else ''))
    deadline = started + FIT_BUDGET
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        # the virtual board runs at the same time, with its own threads
        vboard = pool.submit(hwtest.run, None, True, False, None, lab.LOG) if virtual and not build_only else None
        built = pool.submit(build, out_dir) if pnr else None
        fits = [pool.submit(fit, name, top, files, deadline) for name, top, files in parts]
        arty = pool.submit(arty_fit, deadline)
        for f in concurrent.futures.as_completed(([built] if built else []) + fits + [arty]):
            r = f.result()
            lab.LOG(build_line(r) if f is built else part_line(r))
        res['build'] = built.result() if built else {'skipped': True}
        res['parts'] = [f.result() for f in fits]
        res['arty'] = arty.result()
        if vboard:
            try:
                res['virtual'] = vboard.result()
            except Exception as e:  # noqa: BLE001 (the virtual board never stops the board check)
                res['virtual'] = {'ok': False, 'scenarios': [], 'text': 'the virtual board crashed: %s' % e}
    b, a = res['build'], res.get('arty') or {}
    built_ok = b.get('ok') if not b.get('skipped') else a.get('ok') and a.get('verdict') != 'too big'
    res['ok'] = bool(built_ok) and (not res.get('virtual') or res['virtual'].get('ok', False))
    lab.LOG('board check done (%d s)' % round(time.time() - started))
    res['seconds'] = round(time.time() - started, 1)
    res['text'] = board_text(res)
    return res


# ── in words ────────────────────────────────────────────────────────────────────────────────────────

def _n(x):
    return format(int(x), ',') if float(x).is_integer() else str(x)


def board_text(res):
    """The board check as plain text, for the Lab report."""
    mhz = res.get('clock_mhz', BOARD['clock_mhz'])
    out = ['──── board check: %s (main board) · %s (open-tools place and route) ────' % (ARTY['name'], res.get('board', BOARD['name']))]
    if res.get('hw_commit'):
        out.append('hyperion-hardware %s · hyperion %s' % (res['hw_commit'], res.get('core_commit', '?')))
    if res.get('changed'):
        out.append('changed: ' + ', '.join(('hardware/' if c.get('repo') == 'hardware' else '') + c['path'] for c in res['changed']))
    if res.get('error'):
        out.append('ERROR: ' + res['error'])
    a = res.get('arty')
    if a:
        if a.get('ok'):
            short = {'logic': 'logic (LUT6)', 'ff': 'flip-flops', 'bsram': 'block RAM (36 Kb)', 'dsp': 'DSP48 multipliers'}
            mark = {'fits': '✓', 'tight': '~', 'too big': '✗'}[a['verdict']]
            out.append('%s %s — %s (%s)' % (mark, a['name'], a['verdict'], ' · '.join(
                '%s %s/%s' % (short[k], _n(a['use'][k]), _n(a['capacity'][k])) for k in ('logic', 'ff', 'bsram', 'dsp'))))
        else:
            out.append('? %s — %s' % (a['name'], a.get('why', 'failed')))
    b = res.get('build')
    if b and b.get('skipped'):
        out.append('place and route on a ULX3S: skipped here (GitHub\'s Tests run does it on every push, in about half an hour)')
    elif b:
        if b.get('fits'):
            speed = ''
            if b.get('fmax_mhz'):
                speed = ' · runs at up to %s MHz (%s)' % (b['fmax_mhz'], 'fast enough for the %d MHz clock' % mhz if b.get('fast_enough') else 'TOO SLOW for the %d MHz clock' % mhz)
            out.append('ULX3S place and route: %s fits%s' % ('✓' if b.get('ok') else '✗', speed))
            if b.get('critical_path') and not b.get('fast_enough', True):
                out.append('  the slowest path (where to add a register):')
                out += ['    ' + line for line in b['critical_path']]
        else:
            out.append('ULX3S place and route: ✗ %s (at %s)' % (b.get('why', 'failed'), b.get('step', '?')))
            if b.get('critical_path'):
                out.append('  the slowest path (where to add a register):')
                out += ['    ' + line for line in b['critical_path']]
        if b.get('utilization'):
            out.append('  ' + ' · '.join('%s %s/%s' % (u['label'], _n(u['used']), _n(u['available'])) for u in b['utilization']))
        if b.get('ok'):
            out.append('  bitstream: %s (%s KB), in the GitHub run\'s artifacts' % (b['bitstream'], round(b.get('bitstream_bytes', 0) / 1024)))
        for p in b.get('problems') or []:
            out.append('  > ' + p)
        if not b.get('ok') and b.get('tail'):
            out += ['    ' + line for line in b['tail'].splitlines()[-12:]]
    if res.get('parts'):
        out.append('would each part fit on its own? (after synthesis for this chip; place and route can add 10-20%)')
        for p in res['parts']:
            if not p.get('ok'):
                out.append('  ? %s — %s' % (p['name'], p.get('why', 'failed')))
                for line in (p.get('problems') or [])[:3]:
                    out.append('      > ' + line)
                continue
            mark = {'fits': '✓', 'tight': '~', 'too big': '✗'}[p['verdict']]
            use, pct = p['use'], p['pct']
            short = {'logic': 'logic', 'ff': 'flip-flops', 'bsram': 'block RAM', 'dsp': 'multipliers'}
            detail = ' · '.join('%s %s%%' % (short[k], pct[k]) for k in ('logic', 'ff', 'bsram', 'dsp') if use[k])
            verdict = p['verdict']
            if p.get('over'):
                verdict += ': needs %s' % ', '.join('%s of %s %s' % (_n(use[k]), _n(CAPACITY[k]), short[k]) for k in p['over'])
            out.append('  %s %s — %s%s' % (mark, p['name'], verdict, (' (' + detail + ')') if detail else ''))
        if any('dsp' in (p.get('over') or []) for p in res['parts']):
            out.append('  (a part with too few multipliers can build the rest out of logic, if there\'s logic to spare)')
    if res.get('virtual'):
        out += ['', res['virtual'].get('text', '')]
    t = BOARD['tile'] ** 2
    out += ['', 'what the Arty can do: %d multiply-adds a clock × %d MHz = %.1f billion a second' % (t, ARTY['clock_mhz'], t * ARTY['clock_mhz'] / 1000.0)]
    if b and b.get('fits') and b.get('fmax_mhz'):
        out.append('on the ULX3S the tile could take %s MHz' % b['fmax_mhz'])
    return '\n'.join(out)


def main(argv):
    ap = argparse.ArgumentParser(description='Check Hyperion fits on an Arty A7-100T, and place and route it on a ULX3S 85F.')
    ap.add_argument('--pnr', action='store_true', help='place and route on the ULX3S even for a Lab job (it takes about half an hour)')
    ap.add_argument('--job', help='a Lab job (JSON): put its changes in place, then check the parts they touch')
    ap.add_argument('--build-only', action='store_true', help='just the board build, no fit estimates')
    ap.add_argument('--no-virtual', action='store_true', help='skip the virtual board')
    ap.add_argument('--out', help='write the results here (JSON)')
    ap.add_argument('--dir', help='where the build goes (the bitstream ends up here)')
    ap.add_argument('--log-url', default='', help='send what it\'s doing to the Lab\'s terminal here, while it runs')
    args = ap.parse_args(argv)
    which, changed, names, hw_changed = 'all', [], None, []
    if args.job:
        with open(args.job, encoding='utf-8') as f:
            job = json.load(f)
        lab.live_log(job, args.log_url, prefix='[board] ')
        names = job.get('tests') if isinstance(job.get('tests'), list) else None
        files = [f for f in (job.get('files') or []) if isinstance(f, dict)]
        try:
            # chip files go into the hyperion checkout (core/), board files into this repo
            changed = lab.apply_files([f for f in files if f.get('repo', 'chip') in ('chip', '', None)])
            hw_changed = apply_hw_files([f for f in files if f.get('repo') == 'hardware'])
            for c in changed + hw_changed:
                lab.LOG('your change: %s%s (%s, %d lines)' % ('hardware/' if c.get('repo') else '', c['path'], 'new' if c['new'] else 'edited', c['lines']))
        except ValueError as e:
            res = {'board': BOARD['name'], 'chip': BOARD['chip'], 'clock_mhz': BOARD['clock_mhz'], 'error': str(e), 'parts': []}
            res['text'] = board_text(res)
            changed = None
        which = 'all' if not files or job.get('which') == 'all' else 'affected'
        if changed is None:
            _finish(res, args)
            lab.LOG('ERROR: ' + res['error'])
            lab.LOG.close()
            return 0
    res = check(which, changed, args.dir, args.build_only, names, not args.no_virtual, hw_changed, pnr=args.pnr or not args.job)
    _finish(res, args)
    lab.LOG.close()
    return 0 if args.job or res.get('ok') else 1


def _finish(res, args):
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(res, f)
    print(res['text'])


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

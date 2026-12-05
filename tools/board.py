#!/usr/bin/env python3
"""
Hyperion board check: does it fit on a real FPGA board, how fast can it run, and does it still work?

The board: Sipeed Tang Nano 20K (Gowin GW2AR-LV18QN88C8/I7, 27 MHz crystal).
The tools: yosys (synth_gowin), nextpnr-himbaechel, gowin_pack and iverilog, all from the OSS CAD Suite.
GitHub installs them (.github/workflows/tests.yml and lab-board.yml); a Codespace usually doesn't have them.
The chip itself (the Hyperion TPU) comes from the hyperion repo: tools/hw.py says where it looks.

    python3 tools/board.py                 # build Hyperion for the board, check each part, run the virtual board
    python3 tools/board.py --build-only    # just the board build (and the bitstream)
    python3 tools/board.py --job job.json  # for the Lab: the job's changes in place (in both repos), then all of it

        --out board.json   the results, as JSON
        --dir DIR          where the build goes; the bitstream is DIR/hyperion_tangnano20k.fs
        --no-virtual       skip the virtual board

Three kinds of answer:

    the board build    boards/tangnano20k/hyperion_tangnano20k.v, placed and routed for the real chip with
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
HW_PATH = re.compile(r'(rtl|sim|boards/[a-z0-9_]{1,40})/[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}\.(v|cst)')
BOARD = {
    'name': 'Tang Nano 20K',
    'chip': 'GW2AR-LV18QN88C8/I7',
    'family': 'GW2A-18C',          # nextpnr and gowin_pack
    'synth_family': 'gw2a',        # yosys synth_gowin
    'clock_mhz': 27,
    'top': 'hyperion_tangnano20k',
    'source': 'boards/tangnano20k/hyperion_tangnano20k.v',
    'pins': 'boards/tangnano20k/tangnano20k.cst',
    'bitstream': 'hyperion_tangnano20k.fs',
}
# the board's own parts, each checked on its own (name, top module, files)
PARTS = [
    ('Hyperion tile (8×8 multiply-adds)', 'hyperion_tile', ['core:hyperion_tile.v']),
    ('Hyperion TPU (the tile + memory + commands)', 'hyperion_tpu', ['core:hyperion_tile.v', 'core:hyperion_tpu.v']),
    ('serial port receiver', 'hb_uart_rx', ['rtl/hb_uart.v']),
    ('FIFO (512 bytes)', 'hb_fifo', ['rtl/hb_fifo.v']),
]
CAPACITY = {'logic': 20736, 'ff': 15552, 'bsram': 46, 'dsp': 48}
LABELS = {'logic': 'logic (LUT4)', 'ff': 'flip-flops', 'bsram': 'block RAM', 'dsp': 'multipliers (18×18)'}
BUILD_TIMEOUT = 900
FIT_TIMEOUT = 420
FIT_BUDGET = 1100      # seconds: after this, parts that haven't started are skipped
WORKERS = max(1, min(4, os.cpu_count() or 2))

# What each Gowin cell yosys makes uses up. ALUs (adders) sit in LUT spots; LUT RAM takes 4 of them.
LOGIC_CELLS = {'LUT1': 1, 'LUT2': 1, 'LUT3': 1, 'LUT4': 1, 'ALU': 1,
               'RAM16S1': 4, 'RAM16S2': 4, 'RAM16S4': 4, 'RAM16SDP1': 4, 'RAM16SDP2': 4, 'RAM16SDP4': 4}
BSRAM_CELLS = {'SP', 'SPX9', 'SDP', 'SDPX9', 'SDPB', 'SDPX9B', 'DP', 'DPX9', 'DPB', 'DPX9B', 'ROM', 'ROMX9', 'pROM', 'pROMX9'}
DSP_CELLS = {'MULT9X9': 0.5, 'MULT18X18': 1, 'MULT36X36': 4, 'MULTALU18X18': 1, 'MULTALU36X18': 2,
             'MULTADDALU18X18': 2, 'PADD9': 0.5, 'PADD18': 1, 'ALU54D': 1}
# nextpnr's names for the chip's parts, in words
BEL_NAMES = {'LUT4': 'logic (LUT4)', 'ALU': 'adders (ALU)', 'DFF': 'flip-flops', 'BSRAM': 'block RAM', 'RAM16SDP4': 'LUT RAM',
             'MULT18X18': 'multipliers (18×18)', 'MULT9X9': 'multipliers (9×9)', 'MULT36X36': 'multipliers (36×36)',
             'MULTALU18X18': 'multiply-adders', 'MULTADDALU18X18': 'multiply-adders', 'MULTALU36X18': 'multiply-adders',
             'ALU54D': 'wide adders', 'PADD18': 'pre-adders', 'PADD9': 'pre-adders', 'DSP': 'DSP blocks',
             'IOB': 'pins', 'BUFG': 'clock lines', 'PLL': 'clock makers (PLL)', 'rPLL': 'clock makers (PLL)'}
# the order they're listed in; everything else nextpnr counts (GND, VCC, the wide multiplexers...) is left out
BEL_ORDER = list(BEL_NAMES)


def version(args):
    return lab.first_line(args)


def tools():
    return {'yosys': version(['yosys', '-V']), 'nextpnr': version(['nextpnr-himbaechel', '--version'])}


def have_tools():
    return all(shutil.which(t) for t in ('yosys', 'nextpnr-himbaechel', 'gowin_pack'))


def part_files(files):
    core = hw.need_core()
    return [os.path.join(core, 'verilog', f[5:]) if f.startswith('core:') else os.path.join(HW, f) for f in files]


# ── how much of the chip ────────────────────────────────────────────────────────────────────────────

def use_of(by_type):
    """yosys's cell counts for a Gowin netlist → how much of each kind of resource it uses."""
    use = {'logic': 0, 'ff': 0, 'bsram': 0, 'dsp': 0}
    for cell, n in by_type.items():
        cell = cell.lstrip('\\$')
        if cell in LOGIC_CELLS:
            use['logic'] += LOGIC_CELLS[cell] * n
        elif cell.startswith('DFF'):
            use['ff'] += n
        elif cell in BSRAM_CELLS:
            use['bsram'] += n
        elif cell in DSP_CELLS:
            use['dsp'] += DSP_CELLS[cell] * n
    use['dsp'] = round(use['dsp'], 1)
    return use


def judge(use):
    """Percent of the board for each resource, and a verdict: fits, tight or too big."""
    pct = {k: round(100.0 * use[k] / CAPACITY[k], 1) for k in CAPACITY}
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


def synth_script(files, top, work, json_out=None, iopads=False):
    stat = os.path.join(work, 'stat.json')
    s = 'read_verilog %s; synth_gowin -family %s -top %s%s%s; tee -q -o %s stat -json' % (
        ' '.join(files), BOARD['synth_family'], top, '' if iopads else ' -noiopads',
        (' -json ' + json_out) if json_out else '', stat)
    return s, stat


def fit(name, top, files, deadline):
    """Synthesize one part for the Tang Nano 20K and say how much of the chip it needs."""
    base = {'name': name, 'top': top, 'files': [hw.rel(f) for f in files]}
    if time.time() > deadline:
        return dict(base, ok=False, why='skipped: the board check ran out of time', seconds=0)
    work = tempfile.mkdtemp(prefix='hyperion_fit_')
    try:
        script, stat = synth_script(files, top, work)
        code, out, secs = lab.run(['yosys', '-q', '-p', script], FIT_TIMEOUT)
        if code != 0 and '-noiopads' in out:          # an older yosys without -noiopads
            script, stat = synth_script(files, top, work, iopads=True)
            code, out, secs2 = lab.run(['yosys', '-q', '-p', script], FIT_TIMEOUT)
            secs += secs2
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
    routed = os.path.join(out_dir, 'hyperion_routed.json')
    report = os.path.join(out_dir, 'nextpnr_report.json')
    bit = os.path.join(out_dir, BOARD['bitstream'])
    script, stat = synth_script(files, BOARD['top'], out_dir, json_out=netlist, iopads=True)
    code, out, _ = lab.run(['yosys', '-q', '-l', os.path.join(out_dir, 'yosys.log'), '-p', script], BUILD_TIMEOUT)
    if code != 0 or not os.path.exists(netlist):
        res.update(step='synthesis', why='yosys stopped with an error' if code else 'synthesis ran out of time',
                   problems=lab.problems(out), tail=lab.tail(out), seconds=round(time.time() - t0, 1))
        return res
    try:
        res['synth_use'] = use_of(stat_counts(stat))
    except (OSError, ValueError):
        pass
    code, out, _ = lab.run(['nextpnr-himbaechel', '--json', netlist, '--write', routed, '--device', BOARD['chip'],
                            '--vopt', 'family=' + BOARD['family'], '--vopt', 'cst=' + os.path.join(HW, BOARD['pins']),
                            '--freq', str(BOARD['clock_mhz']), '--report', report], BUILD_TIMEOUT)
    with open(os.path.join(out_dir, 'nextpnr.log'), 'w', encoding='utf-8') as f:
        f.write(out)
    rep = {}
    try:
        with open(report, encoding='utf-8') as f:
            rep = json.load(f)
    except (OSError, ValueError):
        pass
    util = rep.get('utilization') or {}
    res['utilization'] = [{'name': k, 'label': BEL_NAMES[k], 'used': util[k].get('used', 0), 'available': util[k].get('available', 0)}
                          for k in BEL_ORDER if isinstance(util.get(k), dict) and (util[k].get('used') or k in ('LUT4', 'DFF', 'BSRAM'))]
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
    code, out, _ = lab.run(['gowin_pack', '-d', BOARD['family'], '-o', bit, routed], 300)
    if code != 0 or not os.path.exists(bit):
        res.update(step='bitstream', why='gowin_pack couldn\'t make the bitstream', problems=lab.problems(out), tail=lab.tail(out),
                   seconds=round(time.time() - t0, 1))
        return res
    res.update(ok=True, bitstream=BOARD['bitstream'], bitstream_bytes=os.path.getsize(bit), seconds=round(time.time() - t0, 1))
    return res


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
            raise ValueError('not a hyperion-hardware file: %r (use rtl/NAME.v, sim/NAME.v or boards/BOARD/NAME.v)' % path)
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


def check(which='all', changed=None, out_dir=None, build_only=False, names=None, virtual=True, hw_changed=None):
    started = time.time()
    out_dir = out_dir or tempfile.mkdtemp(prefix='hyperion_board_')
    res = {'board': BOARD['name'], 'chip': BOARD['chip'], 'clock_mhz': BOARD['clock_mhz'], 'capacity': CAPACITY,
           'labels': LABELS, 'started': time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(started)), 'parts': [],
           'core_commit': hw.first_line(['git', '-C', hw.need_core(), 'rev-parse', '--short', 'HEAD']),
           'hw_commit': hw.first_line(['git', '-C', HW, 'rev-parse', '--short', 'HEAD']),
           'hw_commit_full': hw.first_line(['git', '-C', HW, 'rev-parse', 'HEAD']),     # the Lab saves a board change from here
           'changed': (changed or []) + (hw_changed or [])}
    if not have_tools():
        res['error'] = 'The board tools (yosys, nextpnr-himbaechel, gowin_pack) aren\'t installed here. GitHub installs them for the Lab.'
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
        built = pool.submit(build, out_dir)
        fits = [pool.submit(fit, name, top, files, deadline) for name, top, files in parts]
        for f in concurrent.futures.as_completed([built] + fits):
            r = f.result()
            lab.LOG(build_line(r) if f is built else part_line(r))
        res['build'] = built.result()
        res['parts'] = [f.result() for f in fits]
        if vboard:
            try:
                res['virtual'] = vboard.result()
            except Exception as e:  # noqa: BLE001 (the virtual board never stops the board check)
                res['virtual'] = {'ok': False, 'scenarios': [], 'text': 'the virtual board crashed: %s' % e}
    b = res['build']
    res['ok'] = bool(b.get('ok')) and (not res.get('virtual') or res['virtual'].get('ok', False))
    lab.LOG('board check done (%d s)' % round(time.time() - started))
    res['seconds'] = round(time.time() - started, 1)
    res['text'] = board_text(res)
    return res


# ── in words ────────────────────────────────────────────────────────────────────────────────────────

def _n(x):
    return format(int(x), ',') if float(x).is_integer() else str(x)


def board_text(res):
    """The board check as plain text, for the Lab report."""
    out = ['──── board check: %s (%s, %d MHz) ────' % (res.get('board', BOARD['name']), res.get('chip', BOARD['chip']), res.get('clock_mhz', 27))]
    if res.get('hw_commit'):
        out.append('hyperion-hardware %s · hyperion %s' % (res['hw_commit'], res.get('core_commit', '?')))
    if res.get('changed'):
        out.append('changed: ' + ', '.join(('hardware/' if c.get('repo') == 'hardware' else '') + c['path'] for c in res['changed']))
    if res.get('error'):
        out.append('ERROR: ' + res['error'])
    b = res.get('build')
    if b:
        if b.get('fits'):
            speed = ''
            if b.get('fmax_mhz'):
                speed = ' · runs at up to %s MHz (%s)' % (b['fmax_mhz'], 'fast enough for the 27 MHz clock' if b.get('fast_enough') else 'TOO SLOW for the 27 MHz clock')
            out.append('board build: %s fits%s' % ('✓' if b.get('ok') else '✗', speed))
        else:
            out.append('board build: ✗ %s (at %s)' % (b.get('why', 'failed'), b.get('step', '?')))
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
    if b and b.get('fits') and b.get('fmax_mhz'):
        out += ['', 'what this board can do: 64 multiply-adds a clock × %d MHz = %.2f billion a second (the tile could take %s MHz)' % (
            BOARD['clock_mhz'], 64 * BOARD['clock_mhz'] / 1000.0, b['fmax_mhz'])]
    return '\n'.join(out)


def main(argv):
    ap = argparse.ArgumentParser(description='Check Hyperion fits on a Tang Nano 20K, and build it for the board.')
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
    res = check(which, changed, args.dir, args.build_only, names, not args.no_virtual, hw_changed)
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

"""
Where everything is, for the hardware tools.

This repo has the board; the chip (the Hyperion TPU) is in the hyperion repo. The tools look for it in:
    $HYPERION_CORE, ./core (what GitHub uses), then ../hyperion (both repos cloned side by side)
Get it with:  git clone https://github.com/dpatel7-dev/hyperion core
"""

import os
import subprocess
import sys

HW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_core():
    for path in (os.environ.get('HYPERION_CORE', ''), os.path.join(HW, 'core'), os.path.join(os.path.dirname(HW), 'hyperion')):
        if path and os.path.isfile(os.path.join(path, 'verilog', 'hyperion_tpu.v')):
            return os.path.abspath(path)
    return None


CORE = find_core()


def need_core():
    if not CORE:
        sys.exit('The Hyperion chip files aren\'t here. Get them with:\n'
                 '    git clone https://github.com/dpatel7-dev/hyperion core\n'
                 '(or set HYPERION_CORE to where the hyperion repo is)')
    return CORE


def lab():
    """The hyperion repo's Lab helpers (tools/lab.py): running tools, the live terminal, problems, tails."""
    core = need_core()
    if os.path.join(core, 'tools') not in sys.path:
        sys.path.insert(0, os.path.join(core, 'tools'))
    import lab as core_lab
    return core_lab


def core_files():
    """The chip files the board needs, from the hyperion repo."""
    core = need_core()
    return [os.path.join(core, 'verilog', f) for f in ('hyperion_tile.v', 'hyperion_tpu.v')]


def rtl_files():
    return [os.path.join(HW, 'rtl', f) for f in ('hb_uart.v', 'hb_fifo.v', 'hyperion_board.v')]


def rel(path):
    """A path as it reads best in a report: core/... for the chip, the rest from this repo."""
    path = os.path.abspath(path)
    if CORE and path.startswith(CORE + os.sep):
        return 'hyperion/' + os.path.relpath(path, CORE)
    if path.startswith(HW + os.sep):
        return os.path.relpath(path, HW)
    return path


def first_line(args):
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=30)
        return (out.stdout or out.stderr).strip().splitlines()[0]
    except (OSError, IndexError, subprocess.TimeoutExpired) as e:
        return str(e)

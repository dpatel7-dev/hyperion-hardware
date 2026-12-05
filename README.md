# Hyperion Hardware

![Tests](https://github.com/dpatel7-dev/hyperion-hardware/actions/workflows/tests.yml/badge.svg)

Everything about putting [Hyperion](https://github.com/dpatel7-dev/hyperion) on a real FPGA board.
The chip lives in the hyperion repo; this repo is the board around it, the tests that pretend to be the
real world, and the program your computer uses to talk to it.

```
 Raspberry Pi 5                          Sipeed Tang Nano 20K (Gowin GW2AR-18, 27 MHz)
 ──────────────                          ─────────────────────────────────────────────
 host/hyperion_board.py ── USB-C ──▶ BL616 ──wire──▶ UART ─▶ FIFO ─▶ Hyperion TPU ─┐
   "multiply these"                     (USB to serial)        (512 B)   8×8 tile    │
   ◀───────────────────────────────────────────────── UART ◀──────────── answers ◀──┘
                                         6 LEDs: alive · receiving · computing · sending · error · lost
```

## What it can do

| | |
| --- | --- |
| The tile | 8×8 int8 multiply-add cells, 64 multiply-adds every clock |
| At 27 MHz | **1.73 billion multiply-adds a second** |
| Matrices | any size: the host cuts them into 8×8 tiles, K up to 256 per pass (longer K is added up in pieces) |
| Answers | 32-bit, or int8 with ReLU and rounding done on the board |
| Commands | PING, LOAD_A, LOAD_B, MATMUL, READ, STATS, LEDS, ECHO, each with a check byte |
| Mistakes | a wrong check byte, an unknown command, a wrong length, matrices that don't fit, a command that stops halfway: it says which, and carries on |
| The wire | 115,200 baud; bytes are read 3 times each, noise is thrown away, a 512-byte FIFO holds the next commands while Hyperion is busy |

## The tests

Nobody has to own the board to know it works:

- **The virtual board** (`tools/hwtest.py`): the board in simulation with the real world around it. A
  computer whose clock runs 3.5% fast or slow, noise spikes on the wire, the reset button pressed in the
  middle of a command (it bounces), a program that stops halfway, commands sent faster than Hyperion can
  answer, the LEDs watched the whole time, and the same test on the **gate-level netlist** yosys makes.
  The computer's side is the real host program, so the same code that talks to the board is tested.
- **The board build** (`tools/board.py`): Hyperion synthesized, placed and routed for the real chip with
  the real pins. It fits or it doesn't, it says the fastest clock it can take, and it makes the
  **bitstream**, the file you load onto the board.
- **The parts**: the serial port against a messy wire, the FIFO with thousands of random bytes.
- **The pretend board** (`host/hyperion_board.py test --fake`): the host program's self-test against
  Hyperion worked out in Python.

GitHub runs all of it on every push. The Lab's **board check** runs it too
([djp7.pythonanywhere.com/hyperion/lab](https://djp7.pythonanywhere.com/hyperion/lab)), with your changes
to either repo in place.

```bash
git clone https://github.com/dpatel7-dev/hyperion-hardware
cd hyperion-hardware
git clone https://github.com/dpatel7-dev/hyperion core     # the chip
./run_tests.sh                                            # everything (needs iverilog and yosys)
python3 tools/hwtest.py --list                            # the virtual board's scenarios
python3 tools/hwtest.py reset noise                       # just these
python3 host/hyperion_board.py test --fake                # the host program, no board needed
```

## Putting it on the real board

[docs/BOARDS.md](docs/BOARDS.md) has every step: what to buy, getting the bitstream from GitHub, loading
it from the Raspberry Pi, and the first things to try. The short version:

```bash
sudo apt install openfpgaloader
openFPGALoader -b tangnano20k hyperion_tangnano20k.fs   # from the Tests run's Artifacts
python3 host/hyperion_board.py test                     # the self-test, on the real board
python3 host/hyperion_board.py bench                    # how fast
python3 host/hyperion_board.py net                      # a small neural network, layer by layer
```

## What's where

```
hyperion-hardware/
├── rtl/
│   ├── hyperion_board.v       the board: reset and buttons, UART, FIFO, the TPU, the LEDs
│   ├── hb_uart.v              the serial port (3 reads a bit, noise and frame errors caught)
│   └── hb_fifo.v              the 512-byte waiting line (in a block RAM)
├── boards/
│   ├── tangnano20k/           the Tang Nano 20K top and its pins (tangnano20k.cst)
│   └── arty_a7/               the Arty A7-35T top and its pins (for Vivado)
├── sim/
│   ├── board_tb.v             the virtual board: crystal, wire, buttons, LEDs, run from a script
│   ├── board_sim_top.v        the board with its slow real-world times made short for simulation
│   ├── uart_tb.v, fifo_tb.v   the parts' tests
├── host/hyperion_board.py     the program on your computer: ping, test, matmul, net, bench, stats, leds
├── tools/
│   ├── hwtest.py              runs the virtual board's scenarios
│   ├── board.py               the real build: fit, speed and the bitstream (OSS CAD Suite)
│   └── hw.py                  where the hyperion repo is
├── v1/                        the first board build (the tiny LM demo), kept with its tests
├── docs/BOARDS.md             the step-by-step guide
└── run_tests.sh               every test that runs without the FPGA tools
```

The chip files (`verilog/hyperion_tpu.v`, `verilog/hyperion_tile.v`) come from the hyperion repo: the
tools look in `$HYPERION_CORE`, `./core`, then `../hyperion`.

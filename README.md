# Hyperion Hardware

![Tests](https://github.com/dpatel7-dev/hyperion-hardware/actions/workflows/tests.yml/badge.svg)

Everything about putting [Hyperion](https://github.com/dpatel7-dev/hyperion) on a real FPGA board.
The chip lives in the hyperion repo; this repo is the board around it, the tests that pretend to be the
real world, and the program your computer uses to talk to it.

```
 a mini PC (or a Jetson, or a Mac)         Arty A7-100T (AMD Artix-7 XC7A100T, 100 MHz)
 ─────────────────────────────────          ────────────────────────────────────────────
 host/hyperion_board.py ── USB ──▶ FT2232 ──wire──▶ UART ─▶ FIFO ─▶ Hyperion TPU ──┐
   "multiply these"          (USB to serial)    2 Mbaud   (2 KB)   16×16 tile     │
   ◀────────────────────────────────────────────────── UART ◀────────── answers ◀──┘
                                 LEDs: alive · receiving · computing · sending · error · lost
```

The main board is the **Arty A7-100T**. A **mini PC** (Intel or AMD, Windows) makes its bitstream with
AMD's Vivado, loads it and talks to it; a **Jetson Orin Nano Super** can load it and talk to it too. GitHub also places and routes Hyperion on a
**ULX3S 85F** with the open tools on every push, as proof it fits a real chip. The Tang Nano 20K is
retired: `v1/` keeps the first version.

## What it can do

| | |
| --- | --- |
| The tile | 16×16 int8 multiply-add cells, 256 multiply-adds every clock |
| On the Arty | 100 MHz: **25.6 billion multiply-adds a second** (15× the Tang Nano) |
| Multipliers | 14 rows use the Artix-7's DSP48 blocks, 2 rows build theirs from logic (on a ULX3S: 9 and 7) |
| The wire | 2,000,000 baud (17× faster than before); bytes read 3 times each, noise thrown away |
| Waiting line | a 2 KB FIFO holds the next commands while Hyperion is busy |
| Matrices | any size: the host cuts them into 16×16 tiles, K up to 256 per pass |
| Answers | 32-bit, or int8 with ReLU and rounding done on the board |
| Commands | PING, LOAD_A, LOAD_B, MATMUL, READ, STATS, LEDS, ECHO, each with a check byte |
| Mistakes | a wrong check byte, an unknown command, a wrong length, a command that stops halfway: it says which, and carries on |

## The tests

Nobody has to own the board to know it works:

- **The virtual board** (`tools/hwtest.py`): the board in simulation with the real world around it. A
  computer whose clock runs 3.5% fast or slow, noise spikes on the wire, the reset button pressed in the
  middle of a command (it bounces), a program that stops halfway, commands sent faster than Hyperion can
  answer, the LEDs watched the whole time, and the same test on the **gate-level netlist** yosys makes.
  The computer's side is the real host program, so the same code that talks to the board is tested.
- **The board check** (`tools/board.py`): Hyperion synthesized for the Arty's Artix-7 (how much of the
  chip it needs), and placed and routed for a real ULX3S 85F with the open tools: it fits or it doesn't,
  the fastest clock it can take, and a bitstream for that board.
- **The parts**: the serial port against a messy wire, the FIFO with thousands of random bytes.
- **The pretend board** (`host/hyperion_board.py test --fake`): the host program's self-test against
  Hyperion worked out in Python.

GitHub runs all of it on every push. The Lab's **board check** runs it too (all but the half-hour place
and route), with your changes to either repo in place.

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

[docs/BOARDS.md](docs/BOARDS.md) has every step: what to get, setting up the mini PC and the Jetson,
making the bitstream with Vivado, loading it, the first things to try, and when a bigger computer is worth it.
The short version, from the Jetson (on the mini PC, Vivado's Hardware Manager loads it, and it's `py` instead of `python3`):

```bash
sudo apt install openfpgaloader                          # on the Jetson
openFPGALoader -b arty_a7_100t hyperion_arty_a7.bit      # the bitstream Vivado made
python3 host/hyperion_board.py test                     # the self-test, on the real board
python3 host/hyperion_board.py bench                    # how fast
python3 host/hyperion_board.py net                      # a small neural network, layer by layer
```

## Hyperion as the specialiser

The models learn the general part on rented GPUs (hyperion-model-training). Then they come home, and Hyperion does
the rest: it carries on training them on **your** data, with every multiply done on the board. Your home, your town,
your market and your marks never leave your desk.

1. Get a line's trained models into each model's folder (the model repos sit next to this one;
   `bash setup.sh` in hyperion-model-training gets them):

       python3 host/specialise.py fetch --line nyx

   It asks for a Hugging Face "Read" token once and doesn't keep it.

2. Specialise one model (or all of them, one after another):

       python3 host/specialise.py hermes --skill home --like my-home.json     # your home (Hermes's examples/ show how)
       python3 host/specialise.py orion --places my-stops.csv --vans 3       # your town
       python3 host/specialise.py kepler --market my-prices.csv              # your market (date,close)
       python3 host/specialise.py phaethon                                   # your /good and /bad marks

   Each shows how the model does on your own worlds before and after.

3. `python3 host/specialise.py status` shows what's here, and what's been specialised.

No board yet? Add `--backend fake` (the pretend board: the same commands, slower), or `--backend numpy` (Hyperion's
exact maths on this computer). The answers are the same, bit for bit.

## What's where

```
hyperion-hardware/
├── rtl/
│   ├── hyperion_board.v       the board: reset and buttons, UART, FIFO, the TPU, the LEDs
│   ├── hb_uart.v              the serial port (3 reads a bit, noise and frame errors caught)
│   └── hb_fifo.v              the 2 KB waiting line (in a block RAM)
├── boards/
│   ├── arty_a7/               the Arty A7-100T top and its pins (for Vivado): the main board
│   └── ulx3s/                 the ULX3S 85F top and its pins (ulx3s_v20.lpf): the open-tools check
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

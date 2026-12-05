# Hyperion on a real board, step by step

Hyperion runs on two big FPGA boards. The **ULX3S 85F** is the main one: every tool it needs is free and
open, GitHub builds its bitstream on every push, and you can load it from a Raspberry Pi or a Mac with no
admin password. The **Arty A7-100T** is the second: more multiplier blocks and a faster clock, but its
bitstream needs AMD's Vivado on a Windows or Linux PC.

| | ULX3S 85F (main) | Arty A7-100T (second) |
| --- | --- | --- |
| Chip | Lattice ECP5 LFE5U-85F | AMD (Xilinx) Artix-7 XC7A100T |
| Logic | 84,000 LUT4s | 101,440 logic cells (63,400 LUT6s) |
| Multiplier blocks | 156 (18×18) | 240 (DSP48) |
| Hyperion on it | 16×16 tile at 50 MHz: **12.8 billion multiply-adds a second** | 16×16 tile at 100 MHz: **25.6 billion** |
| Serial link | 1,000,000 baud (FTDI FT231X) | 1,000,000 baud (FTDI FT2232) |
| Bitstream made by | GitHub, on every push (yosys + nextpnr-ecp5 + ecppack) | Vivado, on your Google Cloud PC |
| About | $235 at Crowd Supply | $299 at Digilent |

## 1. What to ask for

| Thing | Why | About |
| --- | --- | --- |
| **ULX3S 85F** (Crowd Supply, "ULX3S" → the 85F) | the board Hyperion runs on | $235 + shipping |
| A **micro-USB cable that carries data** | the ULX3S's power, loading and serial line (some cables only charge) | $5 |
| (optional) **Arty A7-100T** (Digilent) | the second board: twice as fast | $299 |
| (optional) A micro-USB data cable for the Arty | the same job | $5 |
| Your Raspberry Pi 5 or your Mac | loads Hyperion onto the board and talks to it | (you have them) |

Order the ULX3S early: Crowd Supply ships it from the US in a few business days, but December post is slow.

## 2. Get the bitstream (ULX3S)

The bitstream is the file that turns the FPGA into Hyperion. GitHub makes a new one on every push.

1. Open **github.com/dpatel7-dev/hyperion-hardware** in the browser.
2. Click **Actions**, then **Tests**, then the newest run with a green tick on `main`.
3. Scroll down to **Artifacts** and click **hyperion-ulx3s-bitstream**. A zip file downloads.
4. Unzip it. Inside is `hyperion_ulx3s.bit`.
   ```bash
   cd ~/Downloads
   unzip hyperion-ulx3s-bitstream.zip
   ls       # you should see hyperion_ulx3s.bit
   ```

## 3. Load it onto the board

### From the Raspberry Pi

1. Plug the ULX3S into the Pi with the micro-USB cable (the socket marked **US1**, next to the FTDI chip).
2. Install the loader (once):
   ```bash
   sudo apt update
   sudo apt install -y openfpgaloader
   ```
3. Check the Pi can see the board:
   ```bash
   openFPGALoader --detect -b ulx3s
   ```
   It should print `LFE5U-85`. If it says it can't open the device, put `sudo` in front.
4. Load Hyperion:
   ```bash
   openFPGALoader -b ulx3s ~/Downloads/hyperion_ulx3s.bit
   ```
   LED 0 starts blinking slowly (Hyperion is alive) and LED 6 stays on (its 50 MHz clock is locked). This
   load is gone when the power goes off. To keep it on the board's flash, so it starts by itself:
   ```bash
   openFPGALoader -b ulx3s -f ~/Downloads/hyperion_ulx3s.bit
   ```

### From the Mac (no admin password needed)

The OSS CAD Suite is a folder of tools you unpack in your home folder: nothing is installed system-wide.

1. Go to **github.com/YosysHQ/oss-cad-suite-build/releases**, open the newest release, and download the
   file ending in **darwin-arm64.tgz** (an Apple-silicon Mac) or **darwin-x64.tgz** (an Intel Mac).
2. In Terminal:
   ```bash
   cd ~
   xattr -d com.apple.quarantine ~/Downloads/oss-cad-suite-darwin-*.tgz   # so macOS lets it run
   tar -xzf ~/Downloads/oss-cad-suite-darwin-*.tgz
   source ~/oss-cad-suite/environment                                     # every new Terminal window
   openFPGALoader -b ulx3s ~/Downloads/hyperion_ulx3s.bit
   ```

## 4. Talk to it

1. Get this repo (once):
   ```bash
   cd ~
   git clone https://github.com/dpatel7-dev/hyperion-hardware
   cd hyperion-hardware
   ```
2. On the Pi only: let your user use serial ports (once), then **log out and back in**:
   ```bash
   sudo usermod -aG dialout $USER
   ```
3. Say hello:
   ```bash
   python3 host/hyperion_board.py ping
   ```
   ```
   ✓ Hyperion on /dev/ttyUSB0: HYP2 v2, a 16×16 tile, K up to 256, 50 MHz
   ```
   It finds the port by itself (`/dev/ttyUSB0` on the Pi, `/dev/cu.usbserial-…` on a Mac). To pick one:
   `--port /dev/ttyUSB0`. The tile size and clock come from the board, so the same program works on the Arty.
4. The self-test: every command, with every answer checked against Python:
   ```bash
   python3 host/hyperion_board.py test
   ```
   It ends with `Hyperion board working!` when everything is right.

## 5. Things to try

```bash
python3 host/hyperion_board.py matmul 64 256 64    # a 64×256 times a 256×64, in 16×16 tiles
python3 host/hyperion_board.py net                 # a small neural network, every layer on the board
python3 host/hyperion_board.py bench               # how fast the tile is, and how fast the wire is
python3 host/hyperion_board.py stats               # what it has done, and anything that went wrong
python3 host/hyperion_board.py leds 101010         # take the LEDs over
python3 host/hyperion_board.py leds off            # give them back
```

`bench` shows the thing to fix next: the tile does a 16×256 × 256×16 multiply (65,536 multiply-adds) in
about 6 microseconds, but sending the numbers over the serial line takes about 10 milliseconds.

### The LEDs and buttons (ULX3S)

| LED | On when |
| --- | --- |
| 0 | alive (a slow blink) |
| 1 | receiving a command |
| 2 | computing |
| 3 | sending an answer |
| 4 | something was wrong with a command (for half a second) |
| 5 | a byte was lost (the FIFO was full) |
| 6 | the 50 MHz clock is locked (always on when all is well) |
| 7 | a button is held |

- **PWR** (btn 0) is reset: everything starts again (the counts go back to 0). A long press of PWR turns
  the board off, so press it briefly.
- Hold **FIRE1** (btn 1): LEDs 0 to 5 show how many multiplies Hyperion has done (the last 6 bits).

## 6. The Arty A7-100T

The same board design, with a 16×16 tile at 100 MHz. GitHub checks it fits on every push (the "second
board" line in the board check). The bitstream needs AMD Vivado, which runs on Windows or Linux on an
Intel or AMD processor: your Google Cloud test PC, not the Pi or the Mac.

1. On the Google Cloud PC, download **Vivado ML Standard** (free) from AMD's website. In the installer,
   tick only **Artix-7** under devices: it is much smaller that way.
2. Make a new RTL project for the part **xc7a100tcsg324-1**.
3. Add these files: `boards/arty_a7/hyperion_arty_a7.v`, `rtl/hyperion_board.v`, `rtl/hb_uart.v`,
   `rtl/hb_fifo.v`, and from the hyperion repo `verilog/hyperion_tpu.v` and `verilog/hyperion_tile.v`.
4. Add `boards/arty_a7/arty_a7.xdc` as the constraints, and set `hyperion_arty_a7` as the top module.
5. Click **Generate Bitstream**. When it's done, open **Report Timing Summary**: WNS (worst negative slack)
   must be 0 or more, or it can't run at 100 MHz.
6. Copy `hyperion_arty_a7.bit` to the Pi or the Mac and load it:
   ```bash
   openFPGALoader -b arty_a7_100t hyperion_arty_a7.bit
   ```
7. Talk to it exactly as in step 4: `ping` will say `16×16 tile … 100 MHz`.

## 7. No board yet?

```bash
python3 host/hyperion_board.py test --fake     # the host program against a pretend board (Python)
python3 tools/hwtest.py                        # the virtual board: the real Verilog, in simulation
```

## When something goes wrong

| What you see | What to do |
| --- | --- |
| `no serial ports found` | Use a micro-USB cable that carries data. `ls /dev/ttyUSB*` (Pi) or `ls /dev/cu.usbserial*` (Mac) should show the board. |
| `Permission denied` on `/dev/ttyUSB0` | `sudo usermod -aG dialout $USER`, then log out and back in. |
| `Hyperion didn't answer` | Load the bitstream again (step 3). Is LED 0 blinking and LED 6 on? |
| `can't do 1000000 baud` | An old Linux: try `--baud 115200` only with a bitstream built for 115,200 (`BAUD` in the board's top file). |
| `openFPGALoader` can't find the board | Try `sudo` (Pi), another cable, or another USB socket. |
| Answers wrong, or `link errors` in `stats` | Run `test` again. If the link errors keep growing, try a shorter cable. |

## Talking to Hyperion from your own program

Every command: `A5`, the command, the length (2 bytes, low first), the payload, a check byte.
Every answer: `5A`, a status, the length, the payload, a check byte.
The check byte is every byte after `A5` (or `5A`) XORed together. N is the tile size (16 on both boards):
PING says it.

| Command | Payload | Answer |
| --- | --- | --- |
| `01` PING | none | `HYP2`, version, N, KMAX (2 bytes), clock MHz |
| `10` LOAD_A | K columns of A, N bytes each (A[0][k] … A[N-1][k]) | K (2 bytes) |
| `11` LOAD_B | K rows of B, N bytes each (B[k][0] … B[k][N-1]) | K (2 bytes) |
| `20` MATMUL | none | the clocks it took (4 bytes) |
| `30` READ | mode, shift (mode bit 0: ReLU, bit 1: int8) | C: N×N int32 (1,024 bytes at 16×16) or N×N int8 |
| `40` STATS | none | multiplies, multiply-adds, last clocks (4 bytes each), errors, link errors (2 each) |
| `50` LEDS | bit 7 on: show bits 5-0 | nothing |
| `60` ECHO | 1 to 64 bytes | the same bytes |

Status: `00` OK, `E1` wrong check byte, `E2` unknown command, `E3` wrong length, `E4` A and B don't fit
together, `E5` the command stopped halfway (nothing came for 200 ms).

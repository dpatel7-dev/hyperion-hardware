# Hyperion on a real board, step by step

Hyperion's main board is the **Digilent Arty A7-100T**, and its helper computer is an **NVIDIA Jetson
Orin Nano Super**: both are on Amazon. The Jetson loads Hyperion onto the board and talks to it over USB.
The Arty's bitstream (the file that turns the FPGA into Hyperion) is made by AMD's Vivado, which needs an
ordinary Intel or AMD computer: your Google Cloud PC now, a workstation later.

| | Arty A7-100T |
| --- | --- |
| Chip | AMD (Xilinx) Artix-7 XC7A100T: 101,440 logic cells, 240 DSP48 multiplier blocks |
| Hyperion on it | a 16×16 tile at 100 MHz: **25.6 billion multiply-adds a second** |
| Multipliers | 14 rows of the tile use DSP48 blocks, 2 rows build theirs from logic |
| Serial link | 2,000,000 baud over the same USB cable (FTDI FT2232) |
| GitHub checks | it fits the chip, on every push; the virtual board runs it in simulation |

## 1. What to ask for (all on Amazon)

| Thing | Why | About |
| --- | --- | --- |
| **Digilent Arty A7-100T** | the board Hyperion runs on | $300 |
| A **micro-USB cable that carries data** | the Arty's power, loading and serial line (some cables only charge) | $8 |
| **NVIDIA Jetson Orin Nano Super Developer Kit** | the helper computer: loads Hyperion, talks to it, runs the same models on its GPU to compare | $249 to $399: check the price |
| A **128 GB microSD card** (or an M.2 NVMe SSD) | the Jetson's disk (it doesn't come with one) | $15 (SSD: $40) |
| (later) a workstation | see "When to get a workstation" below | — |

The Jetson comes with its power supply. You also need a screen, keyboard and mouse for its first start
(or set it up headless with NVIDIA's guide).

## 2. Set up the Jetson (once)

1. On another computer, download the **JetPack SD card image** for the Jetson Orin Nano Developer Kit from
   NVIDIA's website, and write it to the microSD card with **balenaEtcher**.
2. Put the card in the Jetson (the slot is under the module), plug in the screen, keyboard, mouse and
   power. Follow the setup screens (name, password, Wi-Fi).
3. Open a terminal and get the tools:
   ```bash
   sudo apt update
   sudo apt install -y git openfpgaloader
   git clone https://github.com/dpatel7-dev/hyperion-hardware
   sudo usermod -aG dialout $USER     # lets you use the serial port: log out and back in after
   ```
   If `apt` can't find `openfpgaloader`, use the OSS CAD Suite instead: download the file ending in
   **linux-arm64.tgz** from github.com/YosysHQ/oss-cad-suite-build/releases, then
   `tar -xzf oss-cad-suite-linux-arm64-*.tgz -C ~` and `source ~/oss-cad-suite/environment`.

## 3. Make the bitstream with Vivado (on the Google Cloud PC)

Vivado only runs on Intel or AMD processors with Windows or Linux, so not on the Jetson (ARM) or the Mac.

1. On the Google Cloud PC, download **Vivado ML Standard** (free, needs an AMD account) from AMD's
   website. In the installer, tick only **Artix-7** under devices: it is much smaller that way.
2. Get both repos:
   ```bash
   git clone https://github.com/dpatel7-dev/hyperion-hardware
   git clone https://github.com/dpatel7-dev/hyperion
   ```
3. In Vivado: **Create Project** → RTL project → part **xc7a100tcsg324-1**.
4. **Add Sources**: `hyperion-hardware/boards/arty_a7/hyperion_arty_a7.v`, `rtl/hyperion_board.v`,
   `rtl/hb_uart.v`, `rtl/hb_fifo.v`, and `hyperion/verilog/hyperion_tpu.v`, `hyperion/verilog/hyperion_tile.v`.
   **Add Constraints**: `hyperion-hardware/boards/arty_a7/arty_a7.xdc`. Set `hyperion_arty_a7` as the top.
5. Click **Generate Bitstream** (about 10 to 20 minutes). Then open **Report Timing Summary**: **WNS**
   (worst negative slack) must be 0 or more, or it can't run at 100 MHz. If it's negative, tell Claude the
   number and the path it names.
6. The file is `<project>/<project>.runs/impl_1/hyperion_arty_a7.bit`. Copy it to the Jetson (with `scp`,
   a USB stick, or upload it to Google Drive and download it).

## 4. Load it onto the Arty (on the Jetson)

1. Plug the Arty into the Jetson with the micro-USB cable (the socket marked **J10**, "PROG UART").
2. Check the Jetson can see it:
   ```bash
   openFPGALoader --detect -b arty_a7_100t
   ```
   It should print `xc7a100t`. If it can't open the device, put `sudo` in front.
3. Load Hyperion:
   ```bash
   openFPGALoader -b arty_a7_100t ~/hyperion_arty_a7.bit
   ```
   LD4 starts blinking (Hyperion is alive). This load is gone when the power goes off. To keep it in the
   board's flash, so it starts by itself:
   ```bash
   openFPGALoader -b arty_a7_100t -f ~/hyperion_arty_a7.bit
   ```

## 5. Talk to it

```bash
cd ~/hyperion-hardware
python3 host/hyperion_board.py ping
```
```
✓ Hyperion on /dev/ttyUSB1: HYP2 v2, a 16×16 tile, K up to 256, 100 MHz
```
The Arty shows up as two ports: `ttyUSB0` is for loading, `ttyUSB1` is Hyperion. The program finds the
right one, and the right speed, by itself. Then the self-test, every command checked against Python:
```bash
python3 host/hyperion_board.py test        # ends with "Hyperion board working!"
```

Things to try:
```bash
python3 host/hyperion_board.py matmul 64 256 64    # a 64×256 times a 256×64, in 16×16 tiles
python3 host/hyperion_board.py net                 # a small neural network, every layer on the board
python3 host/hyperion_board.py bench               # how fast the tile is, and how fast the wire is
python3 host/hyperion_board.py stats               # what it has done, and anything that went wrong
python3 host/hyperion_board.py leds 101010         # take the LEDs over (leds off gives them back)
```

`bench` shows what to fix next: the tile does a 16×256 × 256×16 multiply (65,536 multiply-adds) in about
3 microseconds, but sending the numbers over the serial line takes about 5 milliseconds.

### The LEDs and buttons (Arty)

| LED | On when |
| --- | --- |
| LD4 | alive (a slow blink) |
| LD5 | receiving a command |
| LD6 | computing |
| LD7 | sending an answer |
| LD0 (red) | something was wrong with a command |
| LD1 (red) | a byte was lost (the FIFO was full) |

- **RESET** (the red button): everything starts again.
- Hold **BTN0**: LD4 to LD7 show how many multiplies Hyperion has done (the last 4 bits).

## 6. When to get a workstation

Not yet: the Google Cloud PC runs Vivado, the Jetson runs the board. A workstation (a desktop PC with an
Intel or AMD processor) is worth it when one of these happens:

- **Vivado gets slow on the cloud PC**: a bigger design takes most of an hour to build. Vivado wants
  32 GB of memory or more and fast cores.
- **A bigger FPGA**: boards past the Arty (Kintex-7 or UltraScale+, or a PCIe accelerator card that
  plugs into the computer) need Vivado and often a PCIe slot. PCIe is also how Hyperion gets past the
  serial wire, which is already its slowest part.
- **Training models for Hyperion to run**: a big NVIDIA graphics card trains in hours what the Jetson
  takes days to.

What to look for then: 8 or more cores, 64 GB of memory, a 2 TB SSD (Vivado alone is about 100 GB), a free
PCIe x16 slot, and room for a large graphics card. Ask Claude for current picks when the time comes.

## 7. No board yet?

```bash
python3 host/hyperion_board.py test --fake     # the host program against a pretend board (Python)
python3 tools/hwtest.py                        # the virtual board: the real Verilog, in simulation
```

## When something goes wrong

| What you see | What to do |
| --- | --- |
| `no serial ports found` | Use a micro-USB cable that carries data. `ls /dev/ttyUSB*` should show two ports. |
| `Permission denied` on `/dev/ttyUSB1` | `sudo usermod -aG dialout $USER`, then log out and back in. |
| `Hyperion didn't answer` | Load the bitstream again (step 4). Is LD4 blinking? |
| `openFPGALoader` can't find the board | Try `sudo`, another cable, or another USB socket. |
| Vivado: timing failed (WNS below 0) | Tell Claude the number and the path. A slower clock in `hyperion_arty_a7.v` is the quick fix. |
| Answers wrong, or `link errors` in `stats` | Run `test` again. If the link errors keep growing, try a shorter cable. |

## The ULX3S 85F (if you ever get one)

Hyperion also runs on a **ULX3S 85F** (Lattice ECP5, sold by Crowd Supply, not Amazon), at 25 MHz and
1,000,000 baud. Every tool for it is open, so GitHub places and routes Hyperion on it on every push and
keeps the bitstream in the Tests run's Artifacts (**hyperion-ulx3s-bitstream**):
`openFPGALoader -b ulx3s hyperion_ulx3s.bit`. The host program finds its speed by itself.

## Talking to Hyperion from your own program

Every command: `A5`, the command, the length (2 bytes, low first), the payload, a check byte.
Every answer: `5A`, a status, the length, the payload, a check byte.
The check byte is every byte after `A5` (or `5A`) XORed together. N is the tile size (16): PING says it.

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

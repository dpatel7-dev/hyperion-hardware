# Hyperion on a real board, step by step

Hyperion's main board is the **Digilent Arty A7-100T**. A **mini PC** (any Intel or AMD computer with
Windows) builds Hyperion for it with AMD's Vivado, loads it onto the board, and talks to it over USB. An
**NVIDIA Jetson Orin Nano Super** can load it and talk to it too, and runs AI models on its own GPU.
The Arty's bitstream (the file that turns the FPGA into Hyperion) can only be made by Vivado, and Vivado
only runs on Intel or AMD computers: the mini PC, not the Jetson (ARM) or a Mac.

| | Arty A7-100T |
| --- | --- |
| Chip | AMD (Xilinx) Artix-7 XC7A100T: 101,440 logic cells, 240 DSP48 multiplier blocks |
| Hyperion on it | a 16×16 tile at 100 MHz: **25.6 billion multiply-adds a second** |
| Multipliers | 14 rows of the tile use DSP48 blocks, 2 rows build theirs from logic |
| Serial link | 2,000,000 baud over the same USB cable (FTDI FT2232) |
| GitHub checks | it fits the chip, on every push; the virtual board runs it in simulation |

## 1. What to get

| Thing | Why | About |
| --- | --- | --- |
| **Digilent Arty A7-100T** | the board Hyperion runs on | $300 |
| A **micro-USB cable that carries data** | the Arty's power, loading and serial line (some cables only charge) | $8 |
| A **mini PC**: Intel or AMD, 32 GB memory, 1 TB SSD, Windows 11 (for example a GMKtec M6 Ultra) | builds the bitstream with Vivado, loads it, runs the host program | $550 to $700 |
| **NVIDIA Jetson Orin Nano Super Developer Kit** (optional) | loads Hyperion and talks to it from Linux; runs AI models on its GPU | $399 |
| For the Jetson: a **128 GB microSD card** (marked A2) and a **USB microSD card reader** | its disk, written from the mini PC | $25 to $35 |
| For the Jetson: a **DisplayPort cable** (or DisplayPort-to-HDMI adapter) | its only screen output | $10 to $15 |

The Jetson comes with its power supply. For its first start it also needs a screen, keyboard and mouse
(or set it up headless with NVIDIA's guide).

## 2. Set up the mini PC (once)

1. Finish Windows setup and run Windows Update.
2. Install **Python** from python.org. On the installer's first screen, tick **Add python.exe to PATH**.
3. Install **Git for Windows** from git-scm.com (the default choices are fine). Or skip it and use
   **Code → Download ZIP** on each repo's GitHub page.
4. Open **Terminal** (or PowerShell) and get both repos and pyserial (Windows needs it for the serial port):
   ```
   git clone https://github.com/dpatel7-dev/hyperion-hardware
   git clone https://github.com/dpatel7-dev/hyperion
   py -m pip install pyserial
   ```

## 3. Set up the Jetson (once, if you have one)

1. On the mini PC, download the **JetPack SD card image** for the Jetson Orin Nano Developer Kit from
   NVIDIA's website, and write it to the microSD card (in the card reader) with **balenaEtcher**.
2. Put the card in the Jetson (the slot is under the module), plug in the screen, keyboard, mouse and
   power. Follow the setup screens (name, password, Wi-Fi), and pick the **MAXN SUPER** power mode.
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

## 4. Make the bitstream with Vivado (on the mini PC)

1. Download **Vivado ML Standard** (free, needs an AMD account) from AMD's website. It's a big download,
   so start it first. In the installer, tick only **Artix-7** under devices (it is much smaller that
   way), and leave **Install Cable Drivers** ticked: that's what lets the mini PC see the Arty.
2. In Vivado: **Create Project** → RTL project → part **xc7a100tcsg324-1**.
3. **Add Sources**: `hyperion-hardware/boards/arty_a7/hyperion_arty_a7.v`, `rtl/hyperion_board.v`,
   `rtl/hb_uart.v`, `rtl/hb_fifo.v`, and `hyperion/verilog/hyperion_tpu.v`, `hyperion/verilog/hyperion_tile.v`.
   **Add Constraints**: `hyperion-hardware/boards/arty_a7/arty_a7.xdc`. Set `hyperion_arty_a7` as the top.
4. Click **Generate Bitstream** (about 10 to 20 minutes). Then open **Report Timing Summary**: **WNS**
   (worst negative slack) must be 0 or more, or it can't run at 100 MHz. If it's negative, tell Claude the
   number and the path it names.
5. The file is `<project>/<project>.runs/impl_1/hyperion_arty_a7.bit`. To load it from the Jetson
   instead, copy it there (with `scp`, a USB stick, or Google Drive).

## 5. Load it onto the Arty

Plug the Arty in with the micro-USB cable (the socket marked **J10**, "PROG UART").

**From the mini PC (Vivado):**
1. In Vivado: **Open Hardware Manager** → **Open Target** → **Auto Connect**. It should find `xc7a100t`.
2. **Program Device** → pick `hyperion_arty_a7.bit` → **Program**. LD4 starts blinking (Hyperion is alive).

**From the Jetson (openFPGALoader):**
1. Check the Jetson can see it:
   ```bash
   openFPGALoader --detect -b arty_a7_100t
   ```
   It should print `xc7a100t`. If it can't open the device, put `sudo` in front.
2. Load Hyperion:
   ```bash
   openFPGALoader -b arty_a7_100t ~/hyperion_arty_a7.bit
   ```

Either way, this load is gone when the power goes off. To keep it in the board's flash, so it starts by
itself, the easiest way is from the Jetson:
```bash
openFPGALoader -b arty_a7_100t -f ~/hyperion_arty_a7.bit
```
(Vivado can do it too, with **Add Configuration Memory Device**: ask Claude when you want that.)

## 6. Talk to it

On the Jetson (or any Linux computer, or a Mac):
```bash
cd ~/hyperion-hardware
python3 host/hyperion_board.py ping
```
```
✓ Hyperion on /dev/ttyUSB1: HYP2 v2, a 16×16 tile, K up to 256, 100 MHz
```
On the mini PC (Windows), in Terminal, the same with `py` instead of `python3`:
```
cd hyperion-hardware
py host\hyperion_board.py ping
```
The Arty shows up as two ports (on Windows, one COM port such as `COM4`). The program finds the right
one, and the right speed, by itself. Then the self-test, every command checked against Python:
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

## 7. When to get a bigger computer

Not yet: the mini PC runs Vivado and the board, and training happens elsewhere. A desktop with more
power is worth it when one of these happens:

- **Vivado gets slow**: a bigger design takes most of an hour to build. Vivado likes 32 GB of memory or
  more and fast cores.
- **A bigger FPGA**: boards past the Arty (Kintex-7 or UltraScale+, or a PCIe accelerator card that
  plugs into the computer) need Vivado and often a PCIe slot. PCIe is also how Hyperion gets past the
  serial wire, which is already its slowest part.

## 8. No board yet?

```bash
python3 host/hyperion_board.py test --fake     # the host program against a pretend board (Python)
python3 tools/hwtest.py                        # the virtual board: the real Verilog, in simulation
```

## When something goes wrong

| What you see | What to do |
| --- | --- |
| `no serial ports found` | Use a micro-USB cable that carries data. `ls /dev/ttyUSB*` should show two ports. On Windows: Device Manager → **Ports (COM & LPT)** should show a **USB Serial Port (COM…)**; then add `--port COM4` (your number). |
| `needs pyserial` (Windows) | `py -m pip install pyserial`, then try again. |
| Vivado's Hardware Manager finds no device | Reinstall Vivado's cable drivers (the installer's **Install Cable Drivers**), then unplug and replug the Arty. |
| `Permission denied` on `/dev/ttyUSB1` | `sudo usermod -aG dialout $USER`, then log out and back in. |
| `Hyperion didn't answer` | Load the bitstream again (step 5). Is LD4 blinking? |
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

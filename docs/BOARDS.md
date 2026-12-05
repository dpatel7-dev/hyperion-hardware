# Hyperion on a real board, step by step

This guide uses a **Sipeed Tang Nano 20K** and a **Raspberry Pi 5**. Any Linux computer works the same
way, and a Mac works for talking to the board once it's loaded.

## 1. What you need

| Thing | Why | About |
| --- | --- | --- |
| Sipeed Tang Nano 20K | the FPGA board Hyperion runs on | $25-42 |
| A USB-C cable that carries **data** | power and the serial line (some cables only charge) | $5 |
| Your Raspberry Pi 5 | loads Hyperion onto the board and talks to it | (you have one) |

## 2. Get the bitstream

The bitstream is the file that turns the FPGA into Hyperion. GitHub makes a new one on every push.

1. On the Pi, open **github.com/dpatel7-dev/hyperion-hardware** in the browser.
2. Click **Actions**, then **Tests**, then the newest run with a green tick on `main`.
3. Scroll down to **Artifacts** and click **hyperion-tangnano20k-bitstream**. A zip file downloads.
4. In a terminal on the Pi:
   ```bash
   cd ~/Downloads
   unzip hyperion-tangnano20k-bitstream.zip
   ls       # you should see hyperion_tangnano20k.fs
   ```

## 3. Load it onto the board

1. Plug the Tang Nano 20K into the Pi with the USB-C cable.
2. Install the loader (once):
   ```bash
   sudo apt update
   sudo apt install -y openfpgaloader
   ```
3. Check the Pi can see the board:
   ```bash
   openFPGALoader --detect
   ```
   It should print `GW2AR-18`. If it says it can't open the device, put `sudo` in front.
4. Load Hyperion:
   ```bash
   openFPGALoader -b tangnano20k ~/Downloads/hyperion_tangnano20k.fs
   ```
   LED 0 (nearest the USB socket) starts blinking slowly: Hyperion is alive. This load is gone when the
   power goes off. To keep it on the board's flash, so it starts by itself every time:
   ```bash
   openFPGALoader -b tangnano20k -f ~/Downloads/hyperion_tangnano20k.fs
   ```

## 4. Talk to it

1. Get this repo onto the Pi (once):
   ```bash
   cd ~
   git clone https://github.com/dpatel7-dev/hyperion-hardware
   cd hyperion-hardware
   ```
2. Let your user use serial ports (once), then **log out and back in**:
   ```bash
   sudo usermod -aG dialout $USER
   ```
3. Say hello:
   ```bash
   python3 host/hyperion_board.py ping
   ```
   ```
   ✓ Hyperion on /dev/ttyUSB1: HYP2 v2, a 8×8 tile, K up to 256, 27 MHz
   ```
   It finds the right port by itself (the board shows up as two: `ttyUSB0` is for loading, `ttyUSB1` is
   Hyperion). To pick one: `--port /dev/ttyUSB1`.
4. The self-test: every command, with every answer checked against Python:
   ```bash
   python3 host/hyperion_board.py test
   ```
   It ends with `Hyperion board working!` when everything is right.

## 5. Things to try

```bash
python3 host/hyperion_board.py matmul 64 256 64    # a 64×256 times a 256×64, in 8×8 tiles
python3 host/hyperion_board.py net                 # a small neural network, every layer on the board
python3 host/hyperion_board.py bench               # how fast the tile is, and how fast the wire is
python3 host/hyperion_board.py stats               # what it has done, and anything that went wrong
python3 host/hyperion_board.py leds 101010         # take the LEDs over
python3 host/hyperion_board.py leds off            # give them back
```

`bench` shows the thing to fix next: the tile does a K = 256 multiply in about 10 microseconds, but
sending the numbers over the 115,200-baud serial line takes about a third of a second.

### The LEDs and buttons

| LED (from the USB end) | On when |
| --- | --- |
| 0 | alive (a slow blink) |
| 1 | receiving a command |
| 2 | computing |
| 3 | sending an answer |
| 4 | something was wrong with a command (for half a second) |
| 5 | a byte was lost (the FIFO was full) |

- **S1** is reset: everything starts again (the counts go back to 0).
- Hold **S2**: the LEDs show how many multiplies Hyperion has done (the last 6 bits).

## 6. No board yet?

```bash
python3 host/hyperion_board.py test --fake     # the host program against a pretend board (Python)
python3 tools/hwtest.py                        # the virtual board: the real Verilog, in simulation
```

## When something goes wrong

| What you see | What to do |
| --- | --- |
| `no serial ports found` | Use a USB-C cable that carries data. `ls /dev/ttyUSB*` should show two ports. |
| `Permission denied` on `/dev/ttyUSB1` | `sudo usermod -aG dialout $USER`, then log out and back in. |
| `Hyperion didn't answer` | Load the bitstream again (step 3). Is LED 0 blinking? |
| `openFPGALoader` can't find the board | Try `sudo`, another cable, or another USB socket. |
| Answers wrong, or `link errors` in `stats` | Run `test` again. If the link errors keep growing, try a shorter cable. |

## The Arty A7-35T

The same board design runs on a Digilent Arty A7-35T (100 MHz). It needs Xilinx Vivado (the free
WebPACK edition, on a Windows or Linux PC, not a Raspberry Pi or a Mac):

1. Make a Vivado project for the part **xc7a35ticsg324-1L**.
2. Add `boards/arty_a7/hyperion_arty_a7.v`, `rtl/hyperion_board.v`, `rtl/hb_uart.v`, `rtl/hb_fifo.v`,
   and from the hyperion repo `verilog/hyperion_tpu.v` and `verilog/hyperion_tile.v`.
3. Add `boards/arty_a7/arty_a7.xdc` as the constraints, and set `hyperion_arty_a7` as the top module.
4. Generate Bitstream, then Hardware Manager → Program Device.

## Talking to Hyperion from your own program

Every command: `A5`, the command, the length (2 bytes, low first), the payload, a check byte.
Every answer: `5A`, a status, the length, the payload, a check byte.
The check byte is every byte after `A5` (or `5A`) XORed together.

| Command | Payload | Answer |
| --- | --- | --- |
| `01` PING | none | `HYP2`, version, N, KMAX (2 bytes), clock MHz |
| `10` LOAD_A | K columns of A, 8 bytes each (A[0][k] … A[7][k]) | K (2 bytes) |
| `11` LOAD_B | K rows of B, 8 bytes each (B[k][0] … B[k][7]) | K (2 bytes) |
| `20` MATMUL | none | the clocks it took (4 bytes) |
| `30` READ | mode, shift (mode bit 0: ReLU, bit 1: int8) | C: 64 × int32 (256 bytes) or 64 × int8 |
| `40` STATS | none | multiplies, multiply-adds, last clocks (4 bytes each), errors, link errors (2 each) |
| `50` LEDS | bit 7 on: show bits 5-0 | nothing |
| `60` ECHO | 1 to 64 bytes | the same bytes |

Status: `00` OK, `E1` wrong check byte, `E2` unknown command, `E3` wrong length, `E4` A and B don't fit
together, `E5` the command stopped halfway (nothing came for 200 ms).

# v1: the first board build

This is how Hyperion first went onto a board: a tiny language-model demo (`hyperion_fpga_top.v`) that
takes a byte over the serial port and answers with another. It was built for the Tang Nano 20K on every
push from the hyperion repo, and it's kept here, with its tests, now that boards live in this repo.

| File | What it is |
| --- | --- |
| `hyperion_fpga_top.v` | the v1 core (the Arty A7's pin names) and the tiny LM |
| `uart.v` | the v1 serial port |
| `tangnano20k/` | the v1 Tang Nano 20K top and its pins |
| `arty_a7/hyperion_arty_a7.xdc` | the v1 Arty A7 pins |
| `sim/` | its tests (`./run_tests.sh` runs them) |

The board today is the Hyperion TPU in `rtl/` and `boards/` (see the README one folder up).

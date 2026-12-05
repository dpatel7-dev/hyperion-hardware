#!/bin/bash
# ═════════════════════════════════════════════════════
# HYPERION HARDWARE — the board's tests
#
#   ./run_tests.sh          everything: the board's parts, the old v1 board, the pretend board,
#                           and the virtual board (Hyperion on a Tang Nano 20K, in simulation)
#   ./run_tests.sh quick    the same, with the quicker virtual board scenarios
#   ./run_tests.sh parts    just the board's parts (no virtual board)
#   ./run_tests.sh list     the test list
#
# The chip (verilog/hyperion_tpu.v and verilog/hyperion_tile.v) comes from the hyperion repo.
# It looks in $HYPERION_CORE, ./core, then ../hyperion. To get it:
#   git clone https://github.com/dpatel7-dev/hyperion core
#
# The real board build (yosys + nextpnr-ecp5 + ecppack, for the ULX3S) is tools/board.py: GitHub runs it on every push.
#
# HOW TO ADD A TEST: one line in TESTS below.
#   "Name | files (testbench last) | text printed when it passes | top module | how to synthesize"
#   text  - for no simulation       top  - for no synthesis
#   how   synth (turn it into gates) or elab (just check every part is there and connects up)
# ═════════════════════════════════════════════════════

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'
WHITE='\033[1;37m'; DIM='\033[2m'; BOLD='\033[1m'; NC='\033[0m'
cd "$(dirname "$0")"

# ── where the chip is ──
CORE="${HYPERION_CORE:-}"
for c in "$CORE" core ../hyperion; do
    if [ -n "$c" ] && [ -f "$c/verilog/hyperion_tpu.v" ]; then CORE="$c"; break; fi
done
if [ ! -f "$CORE/verilog/hyperion_tpu.v" ]; then
    echo -e "${RED}✗ The Hyperion chip files aren't here.${NC} Get them with:"
    echo -e "    ${WHITE}git clone https://github.com/dpatel7-dev/hyperion core${NC}"
    exit 1
fi
export HYPERION_CORE="$(cd "$CORE" && pwd)"
TPU="$CORE/verilog/hyperion_tile.v $CORE/verilog/hyperion_tpu.v"
BOARD="rtl/hb_uart.v rtl/hb_fifo.v rtl/hyperion_board.v $TPU"
V1="v1/uart.v v1/hyperion_fpga_top.v"

TESTS=(
"# The board's parts"
"Serial port (UART)            | rtl/hb_uart.v sim/uart_tb.v | Hyperion board UART working! | hb_uart_rx | synth"
"FIFO                          | rtl/hb_fifo.v sim/fifo_tb.v | Hyperion board FIFO working! | hb_fifo | synth"
"ULX3S 85F board (all of it)   | $BOARD boards/ulx3s/ecp5_pll_stub.v boards/ulx3s/hyperion_ulx3s.v | - | hyperion_ulx3s | elab"
"Arty A7-100T board (all of it) | $BOARD boards/arty_a7/hyperion_arty_a7.v | - | hyperion_arty_a7 | elab"

"# v1: the first board build (the tiny LM demo)"
"v1 UART                       | v1/uart.v v1/sim/uart_test.v | UART loopback works | uart | synth"
"v1 FPGA core                  | $V1 v1/sim/fpga_top_test.v | Hyperion FPGA core working | hyperion_fpga_top | synth"
"v1 Tang Nano 20K              | $V1 v1/tangnano20k/hyperion_tangnano20k.v v1/sim/tangnano20k_test.v | Hyperion on a Tang Nano 20K: working | - | -"
)

trim() { local s="$1"; s="${s#"${s%%[![:space:]]*}"}"; printf '%s' "${s%"${s##*[![:space:]]}"}"; }
parse() {
    local a b c d e
    IFS='|' read -r a b c d e <<< "$1"
    T_NAME=$(trim "$a"); T_FILES=$(trim "$b"); T_EXPECT=$(trim "$c"); T_TOP=$(trim "$d"); T_HOW=$(trim "$e")
}

if [ "$1" == "list" ]; then
    for t in "${TESTS[@]}"; do [[ "$t" == \#* ]] && continue; parse "$t"; printf '%s|%s|%s|%s|%s\n' "$T_NAME" "$T_FILES" "$T_EXPECT" "$T_TOP" "$T_HOW"; done
    echo "Virtual board|tools/hwtest.py|Hyperion virtual board working!|-|-"
    echo "Pretend board (the host program)|host/hyperion_board.py|Hyperion board working!|-|-"
    exit 0
fi

for tool in iverilog yosys; do
    command -v $tool &> /dev/null || { echo -e "${YELLOW}installing $tool…${NC}"; sudo apt-get update -qq && sudo apt-get install -y -qq $tool; }
done

PASS=0; FAIL=0; START=$(date +%s)
line() { printf "  %-46s" "$1"; }
ok()   { echo -e "${GREEN}✓ pass${NC}  ${DIM}$1${NC}"; PASS=$((PASS + 1)); }
bad()  { echo -e "${RED}✗ fail${NC}"; [ -n "$1" ] && echo "$1" | head -6 | sed "s/^/        /"; FAIL=$((FAIL + 1)); }

echo ""
echo -e "  ${CYAN}${BOLD}HYPERION HARDWARE${NC}  ${DIM}the board's tests · chip from $HYPERION_CORE${NC}"
echo -e "  ${DIM}$(printf '─%.0s' {1..60})${NC}"

for t in "${TESTS[@]}"; do
    if [[ "$t" == \#* ]]; then echo ""; echo -e "  ${DIM}${t#\# }${NC}"; continue; fi
    parse "$t"
    if [ "$T_EXPECT" != "-" ]; then
        line "$T_NAME"
        OUT=$(iverilog -o /tmp/hw_sim.vvp $T_FILES 2>&1 && vvp -n /tmp/hw_sim.vvp 2>&1)
        if echo "$OUT" | grep -qF -- "$T_EXPECT" && ! echo "$OUT" | grep -qE "✗|^Timeout"; then ok "simulation"
        else bad "$(echo "$OUT" | grep -E "error|Error|✗|Timeout" | head -4)"; fi
    fi
    if [ "$T_TOP" != "-" ]; then
        line "$T_NAME"
        SRC=""; for f in $T_FILES; do [[ "$f" == */sim/* || "$f" == sim/* ]] || SRC="$SRC $f"; done
        if [ "$T_HOW" == "elab" ]; then
            OUT=$(yosys -q -p "read_verilog $SRC; hierarchy -check -top $T_TOP" 2>&1)
            [ $? -eq 0 ] && ok "every part is there and connects up" || bad "$(echo "$OUT" | grep -iE "error" | head -4)"
        else
            OUT=$(yosys -p "read_verilog $SRC; synth -top $T_TOP; stat" 2>&1)
            CELLS=$(echo "$OUT" | awk '/Number of cells:/ {n=$NF} /^ *[0-9]+ +cells *$/ {n=$1} END {print n}')
            [ -n "$CELLS" ] && ok "$CELLS gates" || bad "$(echo "$OUT" | grep -E "ERROR" | head -4)"
        fi
    fi
done

if [ "$1" != "parts" ]; then
    echo ""; echo -e "  ${DIM}The computer's side${NC}"
    line "Pretend board (the host program)"
    OUT=$(python3 host/hyperion_board.py test --fake --seed 7 2>&1)
    echo "$OUT" | grep -q "Hyperion board working!" && ok "$(echo "$OUT" | tail -1 | sed 's/.*: //')" || bad "$(echo "$OUT" | grep "✗")"

    echo ""; echo -e "  ${DIM}The virtual board (sim/board_tb.v + tools/hwtest.py)${NC}"
    QUICK=""; [ "$1" == "quick" ] && QUICK="--quick"
    python3 tools/hwtest.py $QUICK $HWTEST_ARGS | grep -E "^✓|^✗|^    ✗" | sed 's/^/  /'
    if [ "${PIPESTATUS[0]}" -eq 0 ]; then PASS=$((PASS + 1)); echo -e "  ${GREEN}✓ the virtual board passed${NC}"
    else FAIL=$((FAIL + 1)); echo -e "  ${RED}✗ the virtual board found problems${NC} (python3 tools/hwtest.py shows everything)"; fi
fi

echo ""
echo -e "  ${DIM}$(printf '═%.0s' {1..60})${NC}"
if [ $FAIL -eq 0 ]; then echo -e "  ${GREEN}${BOLD}✓ All $PASS passed${NC}  ${DIM}($(( $(date +%s) - START )) s)${NC}"
else echo -e "  ${RED}${BOLD}✗ $FAIL of $((PASS + FAIL)) failed${NC}  ${DIM}($(( $(date +%s) - START )) s)${NC}"; fi
echo ""
[ $FAIL -eq 0 ]

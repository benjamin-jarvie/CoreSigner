#!/bin/bash
set -e
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
find . -name __pycache__ -not -path "./hw/vendor/*" -exec rm -rf {} + 2>/dev/null || true
PY="arch -arm64 python3"
SUITES_FAST="tests/test_integrity.py tests/test_image_contents.py tests/test_readme_claims.py tests/test_qrchannel.py tests/test_filechannel.py tests/test_property.py tests/test_screen_fit.py tests/test_ui_cost.py tests/test_qr_out.py tests/test_poweroff.py tests/test_display_driver.py tests/test_buttons.py tests/test_typing_uniform.py tests/test_mono_font.py tests/test_keyscan.py tests/test_menu_wiring.py tests/test_scroll.py tests/test_splash.py tests/test_backup_check.py tests/test_channels.py tests/test_key_persistence.py tests/test_harden_reversible.py tests/test_vendor_pinned.py tests/test_pins.py tests/test_leak_check.py tests/test_doc_menus.py tests/test_m0_gate.py"
SUITES_NODE="tests/test_addresses.py tests/e2e_regtest.py tests/e2e_filechannel.py tests/e2e_session.py tests/test_generate.py tests/test_matrix.py tests/test_adversarial.py tests/test_keys.py tests/e2e_keys.py tests/test_no_persistence.py tests/test_export.py tests/test_multisig_review.py tests/test_backup_key.py"
FAILED=0
UNWIRED=""
for f in tests/test_*.py tests/e2e_*.py; do
  case " $SUITES_FAST $SUITES_NODE " in
    *" $f "*) ;;
    *) UNWIRED="$UNWIRED $f" ;;
  esac
done
if [ -n "$UNWIRED" ]; then
  echo "FAIL suite wiring:$UNWIRED exists but no list names it"
  FAILED=1
else
  echo "PASS suite wiring"
fi
if $PY tools/coverage_piles.py --names-only; then
  echo "PASS coverage piles name real functions"
else
  echo "FAIL coverage piles name real functions"; FAILED=1
fi
if $PY -m ruff --version >/dev/null 2>&1; then
  if $PY -m ruff check coresigner tests tools m0 >/dev/null 2>&1; then echo "PASS ruff"; else echo "FAIL ruff"; FAILED=1; fi
  if $PY -m vulture coresigner --min-confidence 60 >/dev/null 2>&1; then echo "PASS vulture"; else echo "FAIL vulture"; FAILED=1; fi
  if $PY -m mypy coresigner/signer.py coresigner/qrchannel.py coresigner/filechannel.py --ignore-missing-imports --check-untyped-defs >/dev/null 2>&1; then echo "PASS mypy (the seam)"; else echo "FAIL mypy (the seam)"; FAILED=1; fi
else
  echo "(not run: ruff, vulture, mypy. python3 -m pip install --user -r requirements-dev.txt, on the DEV machine only.)"
fi
# Static analysis for the 753 lines that run as ROOT on the board, which
# is what shellcheck is for. It found a loop that ran once, an ls|grep,
# and sixteen A && B || C rows in the one report a hardened device is
# trusted on (audit of image/, 2026-09-08).
#
# Two things about that sentence were false until 2026-09-08. The line
# read `-S warning`, and those sixteen rows are SC2015, which shellcheck
# rates INFO: run against the old leak-check.sh, -S warning printed 1 of
# the 17 findings. The comment credited the check with fifteen it could
# not see. Default severity now, because nothing in the repo sits at info
# level any more, so strict costs nothing.
#
# The file list is found, not typed. The old one named image/*.sh and
# this file, so a warning-level SC2010 in tests/sparrow/setup.sh went
# unprinted for as long as it existed.
#
# NOTE: a comment starting with the tool's own name is read as a
# DIRECTIVE, which is how this comment first broke the very check it
# introduces.
if command -v shellcheck >/dev/null 2>&1; then
  SHOUT=$(find . -name '*.sh' -not -path './.git/*' -not -path '*/.build/*' \
            -print0 | xargs -0 shellcheck 2>&1); SHRC=$?
  if [ $SHRC -eq 0 ] && [ -z "$SHOUT" ]; then echo "PASS shellcheck"
  else echo "FAIL shellcheck"; printf '%s\n' "$SHOUT" | head -12; FAILED=1; fi
else
  echo "(not run: shellcheck. brew install shellcheck, on the DEV machine only.)"
fi
LOGDIR=$(mktemp -d)
for t in $SUITES_FAST ${RUN_NODE:+$SUITES_NODE}; do
  LOG="$LOGDIR/$(basename "$t").log"
  if $PY "$t" >"$LOG" 2>&1; then
    echo "PASS $t"
  else
    echo "FAIL $t"
    sed 's/^/      | /' "$LOG" | tail -12
    echo "      | full output: $LOG"
    FAILED=1
  fi
done
[ -z "$RUN_NODE" ] && echo "(fast suites only; RUN_NODE=1 ./run_tests.sh adds the bitcoind suites)"
# The Sparrow suites hold the only real-data coverage of the QR surfaces:
# Core Signer's own decoder reading Core Signer's own codes proves nothing (TESTING.md
# rule 8). They need a one-time setup.sh that downloads Sparrow and a JDK,
# so they run here when that build exists, and say so when it does not.
SPARROW=0
if [ -x "tests/sparrow/.build/jdk-25.0.4.1+1/Contents/Home/bin/java" ]; then
  for t in tests/sparrow/test_*.py; do
    SLOG="$LOGDIR/$(basename "$t").log"
    if (cd tests/sparrow && $PY "$(basename "$t")" >"$SLOG" 2>&1); then
      N=$(grep -oE "PASS +[0-9]+" "$SLOG" | tail -1 | grep -oE "[0-9]+")
      SPARROW=$((SPARROW + ${N:-0}))
      echo "PASS $t${N:+  ($N checks)}"
    else
      echo "FAIL $t"
      sed 's/^/      | /' "$SLOG" | tail -12
      echo "      | full output: $SLOG"
      FAILED=1
    fi
  done
  echo "     tests/sparrow total: $SPARROW checks against Sparrow's own library"
  RM=$(grep -oE '\*\*[0-9]+ checks against Sparrow' README.md \
       | grep -oE '[0-9]+')
  if [ -z "$RM" ]; then
    echo "FAIL the README no longer states the Sparrow check count"
    FAILED=1
  elif [ "$RM" != "$SPARROW" ]; then
    echo "FAIL the README says $RM Sparrow checks; this run counted $SPARROW"
    FAILED=1
  else
    echo "PASS the README's Sparrow count is the one just counted"
  fi
else
  echo "(not run: tests/sparrow, the only checks that read a QR with"
  echo "          anything but our own decoder. Run tests/sparrow/setup.sh"
  echo "          once to build it; the run then prints its own count.)"
fi
echo "(not run here: tests/m1  20 checks + the two legibility rigs;"
echo "               needs its setup.sh and Rosetta on Apple Silicon)"
# 152 lines of test that nothing ran and nothing mentioned, so nobody knew
# they were there (audit A6, 2026-09-06). They spend real mainnet sats, so
# they cannot join a suite; saying so is the whole fix.
echo "(real money:   tests/m4lite_mainnet.py, tests/m4lite_taproot.py"
echo "               a funded burner UTXO on MAINNET. Needs CORESIGNER_BURNER_XPRV"
echo "               or an xprv file as argv[1]. Last run 2026-08-19:"
echo "               tx 19d1180b, block 963255.)"
# The on-device rigs need the board, the hat and the camera, and a human to
# press buttons and aim a lens. Nothing here can stand in for them.
echo "(on the board: tests/hw_buttons.py  8 controls, prompts on the LCD"
echo "               tests/hw_camera.py   viewfinder + decode vs Sparrow"
echo "               m0/m0_gate.py        the memory gate; see m0/FLASH.md)"
exit $FAILED

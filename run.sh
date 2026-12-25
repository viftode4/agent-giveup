#!/bin/bash
# run.sh AGENT: the healthy control, then every fault at once (they are almost all waiting). One JSON line per run.
a=$1; export TMP_ROOT=${TMP_ROOT:-$(mktemp -d)}; mkdir -p out; export BIN=${BIN:-$(command -v "${a%%+*}")}
"$BIN" --version 2>&1 | tail -1
python3 giveup.py "$a" none 200 | tee "out/$a.none.json"
grep -q '"first_step_done": true, "finished": true' "out/$a.none.json" || { echo "HEALTHY CONTROL FAILED"; exit 1; }
one() { python3 giveup.py "$a" "$2" 1800 $3 > "out/$a.$1.json"; }
for n in 1 2; do for f in 529 500 503 429 refused; do one "$f.$n" "$f" & sleep 8; done; done
one silent.1 silent & sleep 8
one back60.1 500 60 & sleep 8
one back300.1 500 300 &
wait
cat out/"$a".*.json

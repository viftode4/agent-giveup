#!/bin/bash
# run.sh AGENT: the healthy control, then every fault at once (they are almost all waiting). One JSON line per run.
# PLAN="500 back60 quiet900 ..." picks the runs (quiet900: a healthy model that thinks for 900 seconds); ALONE=1 does them one after another.
a=$1; export TMP_ROOT=${TMP_ROOT:-$(mktemp -d)}; mkdir -p out; export BIN=${BIN:-$(command -v "${a%%+*}")}
"$BIN" --version 2>&1 | tail -1
python3 giveup.py "$a" none 200 | tee "out/$a.none.json"
grep -q '"first_step_done": true, "finished": true' "out/$a.none.json" || { echo "HEALTHY CONTROL FAILED"; exit 1; }
n=0
for f in ${PLAN:-529 500 503 429 refused back60 back300 529 500 503 429 refused back60 back300 silent}; do
  n=$((n+1)); case $f in back*) set -- 500 $((1800+${f#back})) "${f#back}";; *-back*) set -- "${f%%-*}" $((1800+${f##*back})) "${f##*back}";; quiet*|mute*) set -- "${f%%[0-9]*}" 4200 "${f##*[a-z]}";; *) set -- "$f" 1800;; esac
  python3 giveup.py "$a" "$@" > "out/$a.$f.$n.json" & [ -n "$ALONE" ] && wait || sleep 8
done
wait
cat out/"$a".*.json

#!/bin/bash
# The no-change test on every class the 20-instrument table never covered.
#
# One engine at a time, one class at a time, exactly the way the deep run was built: the same
# table_engine.py, the same checkpoints, the same 4h frame - only the origins per instrument are
# 60 rather than 4,380, because a per-class rate needs breadth across instruments far more than
# depth in each.
#
# Resumable: a class/engine pair whose output already exists is skipped, because a deploy restarts
# the container and kills whatever is running.
set -u
cd /app || exit 1
export PYTHONPATH=/app
SERIES=/app/data/bench/classes_series
OUT=/app/data/bench/classes_table
LOG=/app/data/bench/class_table.log
ORIGINS=${ORIGINS:-60}
mkdir -p "$OUT" "$OUT/series"

# class -> the symbols exported for it, from the export summary
CLASSES=$(python3 - <<'PY'
import json
s=json.load(open('/app/data/bench/classes_series/class_export_summary.json'))
for name, info in sorted(s.get('classes', {}).items()):
    if info.get('instruments_exported'):
        print(name)
PY
)

echo "=== class table start $(date -u +%Y-%m-%dT%H:%M:%SZ) origins=$ORIGINS classes=$(echo $CLASSES | tr ' ' ',')" >> "$LOG"

# Engine-outer, class-inner: the six fast engines finish across every class before flowstate_r1
# starts, because a partial answer this afternoon beats a complete one at midnight, and flowstate
# alone is 63% of the total runtime.
prepare_class() {
  class="$1"
  link_dir="$OUT/series/$class"
  mkdir -p "$link_dir"
  # One directory of symlinks per class, so table_engine walks exactly that class.
  python3 - "$class" "$SERIES" "$link_dir" <<'PY'
import json, os, sys
klass, series_dir, link_dir = sys.argv[1], sys.argv[2], sys.argv[3]
summary = json.load(open(os.path.join(series_dir, 'class_export_summary.json')))
symbols = [s for s, info in summary.get('instruments', {}).items() if info.get('class') == klass]
for symbol in symbols:
    src = os.path.join(series_dir, f"{symbol}_4h.csv")
    dst = os.path.join(link_dir, f"{symbol}_4h.csv")
    if os.path.exists(src) and not os.path.exists(dst):
        os.symlink(src, dst)
PY
  count=$(ls "$link_dir" | wc -l)
  echo "=== class $class instruments=$count $(date -u +%H:%M:%S)" >> "$LOG"
}

for class in $CLASSES; do prepare_class "$class"; done

run_engine() {
  eid="$1"; py="$2"; ck="$3"
  for class in $CLASSES; do
    out="$OUT/${class}__${eid}.jsonl"
    if [ -s "$out" ]; then
      echo "=== $class $eid already done, skipped" >> "$LOG"
      continue
    fi
    echo "=== $class $eid start $(date -u +%H:%M:%S)" >> "$LOG"
    "$py" /app/data/bench/table_engine.py --engine "$eid" --checkpoint "$ck" --backend /app \
        --series-dir "$OUT/series/$class" --frames 4h --origins "$ORIGINS" \
        --out "$out" >> "$LOG" 2>&1
    echo "=== $class $eid rc=$? $(date -u +%H:%M:%S)" >> "$LOG"
  done
}

while read -r eid py ck; do
  [ -n "$eid" ] || continue
  [ "$eid" = "flowstate_r1" ] && continue
  run_engine "$eid" "$py" "$ck"
done < /app/data/bench/engines.txt

echo "=== six fast engines done $(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$LOG"
while read -r eid py ck; do
  [ "$eid" = "flowstate_r1" ] || continue
  run_engine "$eid" "$py" "$ck"
done < /app/data/bench/engines.txt
echo "=== class table done $(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$LOG"

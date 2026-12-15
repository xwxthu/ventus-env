#!/usr/bin/env bash
# Audit the small module studies from a separately distributed evidence tree.
set -euo pipefail
s=$(cd "$(dirname "$0")" && pwd)
data=$(realpath "$1")
a=$data/analysis
r=$data/runs
export PYTHONDONTWRITEBYTECODE=1
for group in temporal query-transfer mul-proof; do
  (cd "$r"; sha256sum --quiet -c "$a/revision-20261215/raw/$group-20261215.sha256")
done
python3 -m unittest discover -s "$s/retire-slice"
(cd "$s/temporal-harness" && python3 -m unittest selector.test_selector)
bash "$s/temporal-harness/verify.sh" "$r/temporal-20261215" "$a/temporal-20261215"
(cd "$a/temporal-20261215"
 for task in request_review query_cost hybrid selector_replay; do
   python3 "$task.py" | cmp - "$task.json"
 done)
python3 "$s/mul-proof/verify.py" "$r/mul-proof-20261215" "$a/mul-proof-20261215"
bash "$a/query-transfer-20261215/rerun.sh" verify
echo 'Module results, frozen responses, independent selection and transfer verified.'

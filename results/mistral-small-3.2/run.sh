#!/bin/bash
# The Mistral Small 3.2 run: the DeepSeek run's plan on a second model, one tier and one seed per step.
# A step that fails (for example, the provider is rate-limited) is retried
# after 10 minutes. Only completed steps count: their run folders are listed
# in folders.txt. A failed step's folder stays on disk and is not used.
set -uo pipefail
unset VIRTUAL_ENV
export PYTHONUNBUFFERED=1
MODEL="--model mistralai/mistral-small-3.2-24b-instruct --provider deepinfra/fp8 --workers 1"
ALL4="cluster,cluster+runbooks,cluster+docs,all"
stamp() { while IFS= read -r line; do printf '%s %s\n' "$(date -u +%H:%M:%S)" "$line"; done; }
step() {
  local tmp; tmp=$(mktemp)
  for attempt in 1 2 3 4 5 6; do
    echo "=== $(date -u +%H:%M:%S) start (attempt $attempt): $*"
    if uv run python -m triage.harness $MODEL "$@" 2>&1 | stamp | tee "$tmp"; then
      sed -n 's/.*run folder: //p' "$tmp" >> folders.txt
      rm -f "$tmp"
      return 0
    fi
    echo "=== $(date -u +%H:%M:%S) step failed; retrying in 10 minutes"
    sleep 600
  done
  echo "=== $(date -u +%H:%M:%S) giving up after 6 attempts: $*"
  exit 1
}
for seed in 11 12 13; do
  step --seeds $seed --only hard --arms $ALL4 --repeats 3
  step --seeds $seed --only healthy --arms $ALL4 --repeats 3
  step --seeds $seed --only image-pull --arms $ALL4 --repeats 3
  step --seeds $seed --only service/selector --arms $ALL4 --repeats 3
  step --seeds $seed --only runbook --arms cluster+runbooks,all --repeats 3
  step --seeds $seed --only runbook --arms cluster,cluster+docs --repeats 1
done
echo "=== $(date -u +%H:%M:%S) done: $(wc -l < folders.txt) folders"

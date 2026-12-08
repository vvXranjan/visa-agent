#!/usr/bin/env bash
# R3: fine-tune Gemma 3 4B to read passport photos, on an Apple Silicon Mac, with MLX (QLoRA).
# Then measure the base model and the tuned one on the same benchmark pages.
#
#   bash scripts/finetune_mac.sh setup     install mlx-vlm into this project's .venv
#   bash scripts/finetune_mac.sh data      write 800 + 80 synthetic examples to finetune/data
#   bash scripts/finetune_mac.sh check     validate the training options (no training)
#   bash scripts/finetune_mac.sh train     start training from zero
#   bash scripts/finetune_mac.sh resume    carry on from where the last session stopped
#   bash scripts/finetune_mac.sh status    how far training has got
#   bash scripts/finetune_mac.sh probe     quick check: does the adapter so far write a correct, complete answer?
#   bash scripts/finetune_mac.sh bench     benchmark the base model, then the tuned one (one at a time)
#
# Training runs in sessions. Stop any time with Ctrl+C: the adapter and the optimizer state are saved,
# and `resume` continues from the same step. SESSION_MIN=40 stops (and saves) by itself after 40 minutes.
# A checkpoint is also written every 25 steps, so even a crash loses little.
#
# Settings (put them in front, e.g. SESSION_MIN=30 bash scripts/finetune_mac.sh resume):
BASE=${BASE:-mlx-community/gemma-3-4b-it-4bit}   # 4-bit base: QLoRA
OUT=${OUT:-finetune}
ADAPTERS=${ADAPTERS:-$OUT/adapters-v2}   # run 1 (collapsed) stays in $OUT/adapters for reference
ITERS=${ITERS:-150}            # steps in the whole run (batch 1)
RANK=${RANK:-8}
LR=${LR:-5e-5}                 # gentle: run 1 at 1e-4 on the whole sequence collapsed into repetition
SESSION_MIN=${SESSION_MIN:-0}  # 0 = no time limit
N=${N:-10}                     # benchmark pages per condition
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "MLX needs an Apple Silicon Mac (M1 or later)."; exit 1
fi
[ -d .venv ] && source .venv/bin/activate

RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
# Leave room for macOS: if training needs more than this, MLX stops cleanly instead of swapping.
MAX_MEM=${MAX_MEM:-$(( RAM_GB > 12 ? RAM_GB - 5 : RAM_GB - 2 ))}

preflight() {
  echo "Mac memory: ${RAM_GB} GB. Training may use up to ${MAX_MEM} GB."
  if pgrep -x ollama >/dev/null 2>&1 || pgrep Ollama >/dev/null 2>&1; then
    echo "Ollama is running and may hold gemma3 in memory. Freeing it..."
    ollama stop gemma3:4b >/dev/null 2>&1 || true
  fi
  local swap
  swap=$(sysctl -n vm.swapusage | awk '{print $6}')
  echo "Swap in use now: ${swap}. If this grows a lot while training, close Chrome and other big apps."
}

setup() {
  uv pip install -e ".[dev]" "mlx-vlm>=0.8" || pip install -e ".[dev]" "mlx-vlm>=0.8"
  python -c "import mlx.core as mx; print('metal:', mx.metal.is_available())"
}

data() {
  visa-agent finetune-data --out "$OUT/data" --train 800 --valid 80
}

train_args() {
  # --train-on-completions: the loss counts the answer only. Run 1 also scored the prompt and the
  #   image's 256 placeholder tokens, so "repeat the last token" looked 100% right, and the model
  #   learned to repeat itself (see scripts/ft_probe.py).
  # --grad-checkpoint: recompute activations instead of keeping them, far less memory, a bit more compute.
  echo --model "$BASE" --data "$OUT/data" --iters "$ITERS" --batch-size 1 --train-on-completions \
       --learning-rate "$LR" --lora-rank "$RANK" --lora-alpha $((RANK * 2)) \
       --grad-checkpoint --steps-per-report 5 --steps-per-eval 100 --steps-per-save 25 \
       --output-path "$ADAPTERS" --max-memory-gb "$MAX_MEM" --progress-file "$ADAPTERS/progress.jsonl"
}

check() {
  # shellcheck disable=SC2046
  python -m mlx_vlm.train $(train_args) --dry-run
}

# Run training in the foreground. Ctrl+C, or SESSION_MIN minutes (MLX's own --max-minutes),
# saves the adapter and the optimizer state so `resume` carries on from the same step.
run_session() {
  mkdir -p "$OUT" "$ADAPTERS"
  local limit=()
  [ "$SESSION_MIN" -gt 0 ] && limit=(--max-minutes "$SESSION_MIN")
  python -m mlx_vlm.train "$@" ${limit[@]+"${limit[@]}"} || true   # macOS bash 3.2 + set -u safe
  echo
  status
  echo "Continue later with: bash scripts/finetune_mac.sh resume"
}

train() {
  preflight
  rm -f "$ADAPTERS/trainer_state.safetensors"
  # shellcheck disable=SC2046
  run_session $(train_args)
}

resume() {
  preflight
  local state="$ADAPTERS/trainer_state.safetensors" weights="$ADAPTERS/adapters.safetensors"
  if [ ! -f "$state" ] || [ ! -f "$weights" ]; then
    echo "Nothing to resume yet (no $state). Start with: bash scripts/finetune_mac.sh train"; exit 1
  fi
  # shellcheck disable=SC2046
  run_session $(train_args) --resume-adapter-file "$weights" --resume-state "$state"
}

status() {
  if [ ! -f "$ADAPTERS/progress.jsonl" ]; then echo "No training yet."; return; fi
  python - "$ADAPTERS/progress.jsonl" "$ITERS" <<'PY'
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
it = max((r.get("iteration", 0) for r in rows), default=0)
train = [r for r in rows if "train_loss" in r]
val = [r for r in rows if "val_loss" in r]
print(f"Step {it} of {sys.argv[2]}.", end=" ")
if train: print(f"Training loss {train[-1]['train_loss']:.3f}.", end=" ")
if val: print(f"Validation loss {val[-1]['val_loss']:.3f}.", end=" ")
if train and train[-1].get("step_time"):
    s = train[-1]["step_time"]
    left = (int(sys.argv[2]) - it) * s / 60
    print(f"{s:.0f} s per step, about {left:.0f} min left. Peak memory {train[-1].get('peak_memory', 0):.1f} GB.", end="")
print()
PY
}

wait_for() {
  for _ in $(seq 1 180); do
    curl -sf "http://127.0.0.1:$1/v1/models" >/dev/null 2>&1 && return 0
    sleep 2
  done
  echo "Server on port $1 did not start; see $OUT/server-$1.log"; return 1
}

bench_one() {   # label, extra server args...
  local label=$1; shift
  python -m mlx_vlm.server --host 127.0.0.1 --model "$BASE" --port 8090 "$@" >"$OUT/server-8090.log" 2>&1 &
  local pid=$!
  wait_for 8090 || { kill $pid; return 1; }
  visa-agent vision-bench -n "$N" --models-only --out "evals/VISION_BENCH_${label}.md" \
    --models "gemma-3-4b ${label}=$BASE@http://127.0.0.1:8090/v1" || true
  kill $pid 2>/dev/null; wait $pid 2>/dev/null || true
}

bench() {
  # One model in memory at a time (an 8-16 GB Mac can't hold two comfortably).
  preflight
  bench_one base
  bench_one tuned --adapter-path "$ADAPTERS"
  echo; cat evals/VISION_BENCH_base.md | grep "^| gemma"; cat evals/VISION_BENCH_tuned.md | grep "^| gemma"
}

case "${1:-}" in
  setup) setup ;;
  data) data ;;
  check) check ;;
  train) train ;;
  resume) resume ;;
  status) status ;;
  probe) python scripts/ft_probe.py --adapter "$ADAPTERS" --valid "${PROBE_N:-4}" ;;
  bench) bench ;;
  *) sed -n 2,20p "$0"; exit 2 ;;
esac

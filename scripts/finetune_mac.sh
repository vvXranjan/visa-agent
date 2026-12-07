#!/usr/bin/env bash
# R3: fine-tune Gemma 3 4B to read passport photos, on an Apple Silicon Mac, with MLX (QLoRA).
# Then measure the base model and the tuned one on the same benchmark pages.
#
#   bash scripts/finetune_mac.sh setup     install mlx-vlm into this project's .venv
#   bash scripts/finetune_mac.sh data      write 800 + 80 synthetic examples to finetune/data
#   bash scripts/finetune_mac.sh check     validate the training options (no training)
#   bash scripts/finetune_mac.sh train     train the LoRA adapter (about 30-60 min on an M-series Mac)
#   bash scripts/finetune_mac.sh bench     serve base and tuned models, run the benchmark on both
#   bash scripts/finetune_mac.sh all       everything above, in order
#
# Settings (change by putting them in front, e.g. ITERS=300 bash scripts/finetune_mac.sh train):
BASE=${BASE:-mlx-community/gemma-3-4b-it-4bit}   # 4-bit base: QLoRA, about 6-8 GB of memory
OUT=${OUT:-finetune}
ITERS=${ITERS:-600}
RANK=${RANK:-16}
LR=${LR:-1e-4}
MAX_MEM=${MAX_MEM:-14}                            # GB; training stops and saves above this
N=${N:-10}                                        # benchmark pages per condition
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "MLX needs an Apple Silicon Mac (M1 or later)."; exit 1
fi
[ -d .venv ] && source .venv/bin/activate

setup() {
  uv pip install -e ".[dev]" "mlx-vlm>=0.8" || pip install -e ".[dev]" "mlx-vlm>=0.8"
  python -c "import mlx_vlm, mlx.core as mx; print('mlx-vlm', mlx_vlm.__version__ if hasattr(mlx_vlm, '__version__') else 'ok', '| metal:', mx.metal.is_available())"
}

data() {
  visa-agent finetune-data --out "$OUT/data" --train 800 --valid 80
}

train_args() {
  echo --model "$BASE" --data "$OUT/data" --iters "$ITERS" --batch-size 1 \
       --learning-rate "$LR" --lora-rank "$RANK" --lora-alpha $((RANK * 2)) \
       --steps-per-eval 100 --output-path "$OUT/adapters" \
       --max-memory-gb "$MAX_MEM" --progress-file "$OUT/progress.jsonl"
}

check() {
  # shellcheck disable=SC2046
  python -m mlx_vlm.train $(train_args) --dry-run
}

train() {
  mkdir -p "$OUT"
  # shellcheck disable=SC2046
  python -m mlx_vlm.train $(train_args)
  echo "Adapter saved in $OUT/adapters"
}

wait_for() {
  for _ in $(seq 1 180); do
    curl -sf "http://127.0.0.1:$1/v1/models" >/dev/null 2>&1 && return 0
    sleep 2
  done
  echo "Server on port $1 did not start; see $OUT/server-$1.log"; return 1
}

bench() {
  # Two servers side by side: the base model, and the same model with the adapter.
  python -m mlx_vlm.server --host 127.0.0.1 --model "$BASE" --port 8090 >"$OUT/server-8090.log" 2>&1 &
  P1=$!
  python -m mlx_vlm.server --host 127.0.0.1 --model "$BASE" --adapter-path "$OUT/adapters" --port 8091 >"$OUT/server-8091.log" 2>&1 &
  P2=$!
  trap 'kill $P1 $P2 2>/dev/null || true' EXIT
  wait_for 8090 && wait_for 8091
  visa-agent vision-bench -n "$N" --out evals/VISION_BENCH_FINETUNE.md \
    --models "gemma-3-4b base=$BASE@http://127.0.0.1:8090/v1,gemma-3-4b + LoRA=$BASE@http://127.0.0.1:8091/v1" \
    || true   # a wrong reading makes the command exit 1; the report is still written
  echo "Report: evals/VISION_BENCH_FINETUNE.md"
}

case "${1:-all}" in
  setup) setup ;;
  data) data ;;
  check) check ;;
  train) train ;;
  bench) bench ;;
  all) setup; data; check; train; bench ;;
  *) echo "Unknown step $1"; exit 2 ;;
esac

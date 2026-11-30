#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/scripts/activate_web_cuda.sh"

# Keep the VLM out of the ordinary web-server process. Tagging is an offline,
# single-model job so Planner and VLM weights never need to coexist on GPU.
export LPA_VLM_MODEL_DIR="$LPA_MODEL_ROOT/Qwen3-VL-4B-Instruct/ebb281ec70b05090aa6165b016eac8ec08e71b17"
export LPA_VLM_DEVICE=cuda
export LPA_VLM_DTYPE=bfloat16
export LPA_VLM_QUANTIZATION=none
export LPA_ENFORCE_SHARED_VLM_IDENTITY=true
export LPA_EMBEDDING_MODEL_DIR="$LPA_MODEL_ROOT/bge-small-zh-v1.5/7999e1d3359715c523056ef9478215996d62a620"
export LPA_EMBEDDING_DEVICE=cpu
export LPA_ENFORCE_SHARED_EMBEDDING_IDENTITY=true
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

cd "$ROOT"
exec python scripts/enrich_livephoto_tags.py \
  --library-root "$LPA_DEFAULT_LIBRARY_ROOT" \
  --report "$LPA_STATE_ROOT/logs/livephoto-tagging-report.json" \
  "$@"

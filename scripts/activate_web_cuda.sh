#!/usr/bin/env bash
# Source this file:  source scripts/activate_web_cuda.sh

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  echo "source this script instead of executing it" >&2
  exit 2
fi

export LPA_SSD_ROOT="${LPA_SSD_ROOT:-/mnt/ssd}"
export LPA_CUDA_ENV="$LPA_SSD_ROOT/lpa-web-runtime/env"
export LPA_CACHE_ROOT="$LPA_SSD_ROOT/lpa-cache"
export LPA_STATE_ROOT="$LPA_SSD_ROOT/lpa-web-v2-state"
export LPA_MODEL_ROOT="$LPA_SSD_ROOT/lpa-models"

mkdir -p \
  "$LPA_CACHE_ROOT/pip" \
  "$LPA_CACHE_ROOT/torch" \
  "$LPA_CACHE_ROOT/xdg" \
  "$LPA_CACHE_ROOT/triton" \
  "$LPA_CACHE_ROOT/inductor" \
  "$LPA_CACHE_ROOT/cuda" \
  "$LPA_CACHE_ROOT/pycache" \
  "$LPA_SSD_ROOT/lpa-tmp" \
  "$LPA_STATE_ROOT/agent_work" \
  "$LPA_STATE_ROOT/indexes" \
  "$LPA_STATE_ROOT/logs"

export VIRTUAL_ENV="$LPA_CUDA_ENV"
export PATH="$VIRTUAL_ENV/bin:$PATH"
unset PYTHONHOME

# Package, model, compiler and temporary caches must not fall back to $HOME.
export CONDA_PKGS_DIRS="$LPA_SSD_ROOT/lpa-conda/pkgs"
export PIP_CACHE_DIR="$LPA_CACHE_ROOT/pip"
export UV_CACHE_DIR="$LPA_CACHE_ROOT/uv"
export UV_PYTHON_INSTALL_DIR="$LPA_SSD_ROOT/lpa-web-runtime/python"
export HF_HOME="$LPA_MODEL_ROOT/hf-cache"
export HF_HUB_CACHE="$HF_HOME/hub"
export TORCH_HOME="$LPA_CACHE_ROOT/torch"
export XDG_CACHE_HOME="$LPA_CACHE_ROOT/xdg"
export TRITON_CACHE_DIR="$LPA_CACHE_ROOT/triton"
export TORCHINDUCTOR_CACHE_DIR="$LPA_CACHE_ROOT/inductor"
export CUDA_CACHE_PATH="$LPA_CACHE_ROOT/cuda"
export PYTHONPYCACHEPREFIX="$LPA_CACHE_ROOT/pycache"
export TMPDIR="$LPA_SSD_ROOT/lpa-tmp"
export PYTORCH_ALLOC_CONF="expandable_segments:True"
export TOKENIZERS_PARALLELISM=false

# Exact desktop planner paired with the phone's W4A16 QNN/Genie model.
export LPA_LOCAL_MODEL_DIR="$LPA_MODEL_ROOT/Qwen3-4B-Instruct-2507/cdbee75f17c01a7cc42f958dc650907174af0554"
export LPA_LOCAL_DEVICE=cuda
export LPA_LOCAL_DTYPE=bfloat16
export LPA_LOCAL_QUANTIZATION=none
export LPA_ENFORCE_SHARED_PLANNER_IDENTITY=true
export LPA_EMBEDDING_MODEL_DIR="$LPA_MODEL_ROOT/bge-small-zh-v1.5/7999e1d3359715c523056ef9478215996d62a620"
export LPA_EMBEDDING_DEVICE=cpu
export LPA_ENFORCE_SHARED_EMBEDDING_IDENTITY=true

# Runtime state and generated intermediates also live on SSD.
export LPA_AGENT_WORK_DIR="$LPA_STATE_ROOT/agent_work"
export LPA_MEMORY_FILE="$LPA_STATE_ROOT/production_agent_memory.json"
export LPA_ALBUM_CATALOG_FILE="$LPA_STATE_ROOT/indexes/production_album_catalog.json"
export LPA_ALBUM_OPERATION_LOG_FILE="$LPA_STATE_ROOT/logs/production_album_operations.jsonl"
export LPA_ALBUM_PREPROCESS_INDEX_FILE="$LPA_STATE_ROOT/indexes/production_livephoto_preprocess.jsonl"
export LPA_SEMANTIC_ASSET_INDEX_FILE="$LPA_STATE_ROOT/indexes/production_semantic_assets.json"
export LPA_GRAPH_RUN_LOG_FILE="$LPA_STATE_ROOT/logs/production_graph_runs.jsonl"
export LPA_WEB_SESSION_STORE_FILE="$LPA_STATE_ROOT/production_web_sessions.json"
export LPA_WEB_ARTIFACT_STORE_FILE="$LPA_STATE_ROOT/production_web_artifacts.json"
export LPA_DEFAULT_LIBRARY_ROOT="$LPA_SSD_ROOT/lpa-web-v2-data/live_photo"
export LPA_WEB_ALLOWED_MEDIA_ROOTS="[\"$LPA_SSD_ROOT/lpa-web-v2-data/live_photo\"]"

echo "LPA CUDA environment: $VIRTUAL_ENV"
echo "LPA model: $LPA_LOCAL_MODEL_DIR"
echo "LPA state: $LPA_STATE_ROOT"

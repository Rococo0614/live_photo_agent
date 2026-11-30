# SSD CUDA web runtime

The Anaconda defaults channel is unavailable on the current network, so the
runtime uses a uv-managed CPython 3.11 installation while keeping the existing
Miniconda installation untouched.

## Mapping

| Purpose | SSD path |
|---|---|
| Python 3.11 runtime | `/mnt/ssd/lpa-web-runtime/python` |
| Virtual environment | `/mnt/ssd/lpa-web-runtime/env` |
| Conda package cache | `/mnt/ssd/lpa-conda/pkgs` |
| pip/uv/general cache | `/mnt/ssd/lpa-cache` |
| Hugging Face models/cache | `/mnt/ssd/lpa-models` |
| temporary files | `/mnt/ssd/lpa-tmp` |
| agent state/index/logs | `/mnt/ssd/lpa-web-v2-state` |
| generated artifact registry | `/mnt/ssd/lpa-web-v2-state/production_web_artifacts.json` |
| 4K Live Photo fixtures | `/mnt/ssd/lpa-web-v2-data/live_photo` |
| worktree convenience link | `.venv -> /mnt/ssd/lpa-web-runtime/env` |

## Pinned inference stack

```text
Python       3.11.18
PyTorch      2.9.1+cu128
Torchvision  0.24.1+cu128
Transformers 4.57.6
Accelerate   1.x
Planner      Qwen/Qwen3-4B-Instruct-2507@cdbee75f...
Precision    BF16 (desktop), W4A16 QNN (phone)
```

Activate with:

```bash
source scripts/activate_web_cuda.sh
```

Run with:

```bash
scripts/run_web_cuda.sh
```

After changing code or any `LPA_*` mapping, stop the existing uvicorn process
and start it again with this script. A running process does not inherit updated
environment variables; otherwise it may continue writing legacy
`web_sessions.json`/`album_preprocess_index.jsonl` while a newly started process
uses the isolated `production_*` files. Protocol v3 makes this stale-process
condition visible in the browser and disables text submission.

Run offline Live Photo semantic tagging separately (with the web server stopped):

```bash
scripts/run_livephoto_tagging.sh --force
```

This process loads only Qwen3-VL-4B-Instruct on GPU, writes semantic tags to the
SSD preprocess index, releases the VLM, then builds the pinned CPU BGE index and
exits. The ordinary web server does not export `LPA_VLM_MODEL_DIR`, preventing
Planner and VLM from accidentally staying resident on the GPU together.

Pinned VLM and retrieval model:

```text
Qwen/Qwen3-VL-4B-Instruct@ebb281ec70b05090aa6165b016eac8ec08e71b17
desktop: BF16 safetensors
phone:   W4A16 QNN/Genie

BAAI/bge-small-zh-v1.5@7999e1d3359715c523056ef9478215996d62a620
desktop: HF safetensors, CPU mean pooling + L2
phone:   ONNX, CPU, bge-small-zh-v1.5-mean-v1
```

Do not run the web server from the base Conda environment: doing so moves pip,
Torch, Hugging Face and compiler caches back under the system disk.

## 4K validation fixtures

Three 3840×2160 clips from
`LianeMarilin/4k-video-annotations@d1ddfc98dfd452653cc54c951e790440332f0c25`
were converted with the existing `live_photo_cli batch-from-video` path. They
are for internal technical validation only; source rights are not asserted.

```text
/mnt/ssd/lpa-web-v2-data/4k-source/download-manifest.json
/mnt/ssd/lpa-web-v2-data/live_photo/conversion-manifest.json
```

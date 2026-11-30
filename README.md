# Live Photo Agent

这是一个面向单用户本地设备的 Live Photo 助手。项目不是让大模型自由编排所有媒体工具，而是提供三条明确的工作流：

1. **正向生成**：用户在画布中选择素材、套用模板并调整空间位置；后台严格按布局执行。
2. **模板解析**：上传完整 Live Photo，解析空间布局和粗粒度时间窗口，保存为可复用模板。
3. **智能拼贴**：自然语言搜索素材，从统一模板库中选择已有模板并生成；生成后可在当前会话中替换 slot 素材或更换模板。

第一版只支持固定媒体处理（调色、调速、裁剪、稳定、主体抠像叠加等）。任意视频扩散、inpainting 和生成式改造暂不属于可执行能力。

底层仍保留 Agent/工具接口，主要用于第三路的自然语言解析、素材检索和评测：

1. 后台扫描相册中的所有 Live Photo 与用户选中的 Live Photo
2. 接收用户文字输入，后续可扩展为语音转文字输入
3. 使用大模型做意图理解与执行规划
4. 准备相册上下文与候选素材上下文
5. 按规划挑选工具并执行
6. 生成结果、沉淀记忆、输出复盘

当前实现同时支持本地 planner 评测、真实工具执行、统一模板库和图像质量打分扩展（CLIPIQA/MUSIQ）。

## 项目结构

- `src/live_photo_agent/api.py`: FastAPI 入口
- `src/live_photo_agent/orchestrator.py`: 主流程编排
- `src/live_photo_agent/brain.py`: 本地规划大脑和第三路聊天命令解析
- `src/live_photo_agent/tools.py`: 工具注册与执行
- `src/live_photo_agent/library.py`: 相册扫描与素材索引
- `src/live_photo_agent/memory.py`: 记忆与复盘
- `src/live_photo_agent/foundation/retrieval/template_library.py`: 内置和自定义模板的唯一来源
- `src/live_photo_agent/execution/direct_layout.py`: 第一路确定性布局执行器

## 快速开始

### 1) 创建环境

先确认 `ffmpeg` 可用（L0 媒体工具依赖 `ffmpeg`/`ffprobe`，且必须带 `libx264`）：

```bash
ffmpeg -encoders | grep libx264   # 无输出则需先安装
# Ubuntu/Debian: sudo apt install ffmpeg
# 或装进 conda 环境: conda install -c conda-forge ffmpeg
```

```bash
# Option A: reproducible web base (no model required)
conda env create -f environment.web.yml
conda activate live-photo-agent-web

# Option B: venv (Python 3.11+)
python -m venv .venv
source .venv/bin/activate
pip install -e .[dev]

uvicorn live_photo_agent.api:app --reload
```

默认无需模型即可启动，运行在 `deterministic` 模式。组件状态可查看：

```bash
curl http://127.0.0.1:8000/api/readiness
```

只有配置本地目录并安装对应 extra 后，Planner、VLM、BGE 才会被标记为可用：

```bash
pip install -e .[models,retrieval,livephoto]
```

### 与手机端一致的文字 Planner

第三个“纯文字交互”模块固定使用：

```text
Qwen/Qwen3-4B-Instruct-2507
revision cdbee75f17c01a7cc42f958dc650907174af0554
```

电脑端加载官方 Hugging Face safetensors，手机端加载同一权重派生的 W4A16 QNN/Genie 包。
不要用本机已有的 `Qwen3-4B-Thinking-2507` 替代，它不是当前手机生产模型。

下载命令：

```bash
pip install -e .[download]
python scripts/download_planner_model.py --output-root /mnt/ssd/lpa-models
```

Live Photo 前置语义标注使用与手机 QNN 包同源的 VLM：

```bash
python scripts/download_vlm_model.py --output-root /mnt/ssd/lpa-models
python scripts/download_embedding_model.py --output-root /mnt/ssd/lpa-models
scripts/run_livephoto_tagging.sh --force
```

网页端暂不实现的 vivo SDK 工具通过 `/api/v2/chat/mobile-tool-stubs` 暴露同名 null stub。
stub 只证明模型路由和host绑定到达正确工具；返回 `artifact=null`、`implemented=false`、
`publish_eligible=false`，不得当作媒体执行成功。

纯文字交互入口为 `POST /api/v2/chat/turn`。它先让模型选择语义族，再由host按媒体类型和素材
数量过滤候选工具，最后进行原生function-call并绑定服务端session中的真实asset ID。
浏览器把当前选择作为同一个 turn 的快照提交；服务端在一次 revision 中原子写入素材状态、
user/assistant 消息与审计，不再在发送前执行两次独立的 assets/selection 更新。
无素材时允许问候和普通对话；编辑请求由 Qwen 提炼 `asset_query/requested_count`，host 使用固定
BGE 索引检索真实素材，再进入媒体/数量过滤与工具绑定。无法提炼查询或没有匹配时才返回
`needs_assets`，不会调用工具。
对话消息保存在服务端session并用于后续多轮语义路由。
前后端通过文字交互协议版本握手；代码或环境更新后如果旧 uvicorn 仍在运行，页面会禁用发送并
明确提示重启，而不是让新版 HTML 调用旧后端。

生成模块完成真实导出后，`AgentResponse.web_artifacts` 会返回不含本地路径的预览链接。结果区
显示封面；点击“打开 Live 预览与播放器”会进入独立页面，播放从容器解析出的 MP4，并可下载
打包 Live Photo JPG。浏览器展示的是封面与运动轨组合，不冒充原生 Live Photo 控件。

### 2) 环境说明

- `environment.web.yml` 只恢复网页基础环境，不会安装或下载任何模型。
- Planner/VLM/BGE 是独立可选组件；缺少任一组件只禁用对应能力。
- **CUDA 版本下限**：`torch` 必须是 **cu128 及以上**。Blackwell 显卡（RTX 50xx）算力为 `sm_120`，
  任何 cu121 wheel 都不含该架构，跑 CUDA kernel 会直接报
  `no kernel image is available for execution on the device`。
- **transformers 版本下限**：本地 VLM 使用 Qwen3-VL 时，应使用与模型仓库兼容的 transformers 版本。
- `ffmpeg` 不从 conda `defaults` 安装：该 channel 的构建剥离了 GPL 组件、不含 `libx264`，
  会导致 L0 的 trim/concat/export 失败。请用系统 ffmpeg 或 conda-forge 版本。
- IQA 评测依赖（`pip install -e .[iqa]`）与新版 `torch` 可能冲突，需要时再单独安装。
- GPU 模型环境需按本机 CUDA/驱动单独选择 PyTorch wheel；不要由基础环境文件猜测。

当前分割相关说明：`media_ops.segment_subject` 使用 `cv2.grabCut`，
`extract_subject_matte_frames` 使用 MOG2/KNN 背景减除，**均为 CPU 实现**。
pip 版 `opencv-python-headless` 不带 CUDA，且 OpenCV 本身没有 CUDA 版 grabCut，
因此这两个算子无法通过装 GPU 版 OpenCV 加速。

### 3) 运行测试

```bash
pytest
python tests/evals/run_planner_eval.py --max-cases 10
```

## 示例请求

```bash
curl -X POST http://127.0.0.1:8000/agent/execute \
  -H 'Content-Type: application/json' \
  -d '{
    "user_id": "demo-user",
    "text": "帮我找出海边日落的 live photo，并生成一个适合朋友圈的精选建议",
    "library_root": "./sample_library",
    "selected_asset_ids": [],
    "input_image_paths": [],
    "input_video_paths": []
  }'
```

说明：

1. `library_root` 是固定相册目录，系统会始终先扫描。
2. `input_image_paths` / `input_video_paths` 是可选显式输入，适合“临时新增素材”场景。
3. 未指定素材时，系统仍会基于固定相册目录完成候选构建与编排。

### 离线预处理索引构建（推荐先执行）

建议先离线构建一次预处理索引，让运行时优先消费稳定摘要：

```bash
python -m live_photo_agent.offline_preprocess_cli \
  --library-root ./data/live_photo_decoded
```

增量更新（默认）会复用未变化资产；强制全量重建可加 `--force`：

```bash
python -m live_photo_agent.offline_preprocess_cli \
  --library-root ./data/live_photo_decoded \
  --force
```

自动化场景可使用 `--json` 输出结构化报告。

预处理索引采用分层摘要：

1. `technical_signals`：文件指纹、图片尺寸/亮度/清晰度、视频时长/FPS/编码等标准信息。
2. `coarse_semantics` / `semantic_signals`：由本地量化 VLM 语义分析器生成，包含场景、主体、动作、声音和可检索摘要；模型按需加载，索引优先复用已有摘要。
3. `provenance`：记录各层生产者和版本，支持按模型、Prompt 与资产指纹增量更新。

相册重新扫描只刷新技术层；资产指纹未变化时会保留已有语义层，文件变化后则使旧语义结果失效。运行时检索会优先使用这些语义字段来匹配用户需求。

## 相册前处理与底座管理（DCIM）

项目默认把手机导出的 `DCIM` 目录作为底座相册输入（可通过 `LPA_DEFAULT_LIBRARY_ROOT` 覆盖）。

当前行为：

1. 自动扫描 `library_root` 下所有图片/视频文件。
2. 对同 stem 的 `jpg + mp4/mov` 进行 live photo 配对。
3. 对 `.jpg/.jpeg` 进一步判断是否为“嵌入式 live photo 容器”（同为 jpg 后缀但含 mp4 payload）。
4. 按相对目录自动归档 `album_name`（例如 `Camera/2026_07`）。
5. 每次扫描同步相册台账，新增/更新/删除都会记录，不影响其他相册目录。

底座文件：

1. `LPA_ALBUM_CATALOG_FILE`（默认 `.album_catalog.json`）
2. `LPA_ALBUM_OPERATION_LOG_FILE`（默认 `.album_operations.jsonl`）

可配置环境变量：

```bash
export LPA_DEFAULT_LIBRARY_ROOT=/path/to/DCIM
export LPA_ALBUM_CATALOG_FILE=/path/to/.album_catalog.json
export LPA_ALBUM_OPERATION_LOG_FILE=/path/to/.album_operations.jsonl
```

## 可观测与可回放

LangGraph 运行会输出结构化轨迹并支持回放快照：

1. 每次 run 生成唯一 `run_id`。
2. 每个策略节点/执行节点写入 `trace`（时间、节点、事件、摘要）。
3. 同时保存 `replay_snapshot`（请求摘要、策略模式、plan 摘要、校验结果）。

默认日志文件：

1. `LPA_GRAPH_RUN_LOG_FILE`（默认 `.graph_runs.jsonl`）

可配置环境变量：

```bash
export LPA_GRAPH_OBSERVABILITY_ENABLED=true
export LPA_GRAPH_RUN_LOG_FILE=/path/to/.graph_runs.jsonl
export LPA_PLANNER_CLARIFICATION_POLICY=balanced
export LPA_PLANNER_TOOL_CONSTRAINT_POLICY=strict
```

在线返回中会包含 `context.graph_observability`，用于快速定位：

1. `run_id`
2. `route_reason`
3. `trace`
4. `replay_snapshot`

## Live Photo conversion CLI

If your source/target data format is single-file Live Photo (JPEG primary + embedded MP4), use:

```bash
# unpack single-file motion photo into jpg + mp4
python src/live_photo_agent/capability/live_photo_cli.py unpack \
  /path/to/input_motion_photo.jpg \
  --out-dir /path/to/output_dir

# pack jpg + mp4 back into a single-file motion photo
python src/live_photo_agent/capability/live_photo_cli.py pack \
  --image /path/to/frame.jpg \
  --video /path/to/motion.mp4 \
  --output /path/to/final_motion_photo.jpg

# optional: normalize legacy data folders into a 3-folder layout
python src/live_photo_agent/capability/live_photo_cli.py normalize-layout \
  --data-root ./data \
  --apply
```

Notes:

- Use `live_photo_cli.py` as the single conversion entrypoint for unpack/pack/layout tasks.
- Internal processing in this project still uses split `jpg + mp4` for tool compatibility.
- `pack` mode requires `pyexiv2` (included in both conda environment files).
- Recommended data layout is exactly:
  - `data/live_photo` (source single-file live photos)
  - `data/live_photo_decoded` (decoded jpg/mp4 pairs)
  - `data/repacked` (repacked outputs)

## Local planner and VLM

当前运行时只保留本地 Hugging Face 模型路径。纯文字 Planner 在桌面端默认使用原始 BF16
权重；手机端才使用 W4A16 QNN 量化。VLM 的量化策略独立配置。模型路径和设备配置建议放在
本地 `.env` 中，仓库只提交 `.env.example`。

Local HF example:

```bash
export LPA_LOCAL_MODEL_DIR='/mnt/ssd/lpa-models/Qwen3-4B-Instruct-2507/cdbee75f17c01a7cc42f958dc650907174af0554'
export LPA_LOCAL_DEVICE=cuda
export LPA_LOCAL_DTYPE=bfloat16
export LPA_LOCAL_QUANTIZATION=none
```

## IQA 质量评估（开源默认可用）

项目已接入图像质量评估通道，支持以下模型：

1. `clipiqa`
2. `musiq`

在 CPU 场景下建议优先使用 `clipiqa`（推理更快）。

评测脚本示例：

```bash
python tests/evals/run_planner_eval.py \
  --quality-mode cloud \
  --quality-image-model clipiqa \
  --quality-image-fields result_jpeg_path,output_jpeg_path,jpeg_path \
  --quality-image-weight 0.6 \
  --quality-text-weight 0.4 \
  --result-only-pass \
  --result-score-threshold 0.75 \
  --max-quality-retries 2
```

如果你要仅验证 IQA 模型是否可用：

```bash
python - <<'PY'
import pyiqa
metric = pyiqa.create_metric('clipiqa', device='cpu')
print('clipiqa ready')
PY
```

### 本地 Planner 身份检查

当前代码不再支持云端 Planner endpoint。启动后用以下接口检查模型身份和可用状态：

```bash
curl http://127.0.0.1:8000/api/v2/chat/model
curl http://127.0.0.1:8000/api/readiness
```

只有 repo、revision、文件完整性和本地运行依赖全部满足时，纯文字模块才会启用 Planner。

## 开源发布建议

1. 不要在仓库中提交真实 API Key、Workspace ID 或任何凭据。
2. 建议仅通过环境变量注入密钥，示例值使用占位符。
3. 如果仓库已有历史密钥泄露，发布前先轮转密钥并清理历史。
4. 为 PR 设置最小检查：`pytest` 与 `tests/evals/run_planner_eval.py --max-cases 10`。

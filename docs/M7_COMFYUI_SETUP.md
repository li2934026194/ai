# ComfyUI 安装、连接与首次真实验收

## 先选运行方式：这个项目需要一个可访问的 ComfyUI API

M7 支持普通 ComfyUI 服务和官方 Comfy Cloud v2。普通服务仍使用 `/upload/image`、`/prompt`、`/history` 和 `/view`。显式配置的 `COMFYUI_BASE_URL` 优先，云端任务单独记录服务类型，以便重启后查询。

### 连接官方 Comfy Cloud

1. 使用有 API 权限的付费订阅登录开发者平台，为 M7 创建专用 API Key。[官方接入说明](https://docs.comfy.org/development/deploy/cloud)
2. 在本机 `backend/.env` 设置 `COMFY_CLOUD_API_KEY`，将 `COMFYUI_BASE_URL` 留空，从 `backend` 安装 `requirements.txt`，然后重启后端。
3. 在 `backend` 运行 `.venv\Scripts\python.exe -m scripts.check_comfy_cloud`。它用一个不存在的资源 id 探测素材与任务接口（预期返回 404），据此确认密钥已被接受，不提交生成任务。云端尚未实现任务列表接口（`GET /api/v2/jobs` 返回 501），所以不能用列任务来检查鉴权。
4. 在云工作区按用途导出 API 格式工作流，按下方步骤发布。首次只试一张低分辨率图片时，在云工作流中把批量设为 1。M7 的套图接口会提交五张。短视频可先用模型支持的最低分辨率和最短时长验证效果，M7 正式成片仍按 15 秒、9:16 验收。

选择本机推理时，可从 [Comfy Desktop 官方下载页](https://www.comfy.org/download) 安装 ComfyUI build，再配置模型文件和视频节点。

本机 DxDiag 结果：`AMD Radeon (TM) Graphics`，Dedicated Memory 1007 MB，Shared Memory 15767 MB。可以安装 ComfyUI 做启动与轻量图片尝试，但不能据此保证 GPU 推理可用；先不要下载大型视频模型。完整 M7 视频生成需要实际跑通兼容的视频工作流和 FFmpeg，当前设备能力尚未验证。

### 已跑通的最小云端图片工作流（2026-12-04 实测）

官方 Cloud 除了 SDK 用的 `/api/v2`（assets / jobs / models）之外，还提供标准 ComfyUI 接口，可用来确认工作区到底有哪些模型和节点：

- `GET /api/object_info`：实测返回 3939 个节点类、85 个 checkpoint（含 SD1.5、SDXL、Flux、SD3.5）；
- `GET /api/workflows`：账号已存的工作流；本账号两条都是空壳，不能直接复用。

下面这张 8 节点图已在本机实测跑通（1 张、约 10 秒），可直接用于链路验证：

```json
{
  "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "v1-5-pruned-emaonly-fp16.safetensors"}},
  "2": {"class_type": "LoadImage", "inputs": {"image": "{{reference_image}}"}},
  "3": {"class_type": "VAEEncode", "inputs": {"pixels": ["2", 0], "vae": ["1", 2]}},
  "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{prompt}}", "clip": ["1", 1]}},
  "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry, distorted, extra objects, text, watermark", "clip": ["1", 1]}},
  "6": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
      "latent_image": ["3", 0], "seed": 7, "steps": 8, "cfg": 6.0,
      "sampler_name": "euler", "scheduler": "normal", "denoise": 0.6}},
  "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
  "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": "m7_main"}}
}
```

出图尺寸由参考图与 checkpoint 决定，图里没有 `{{width}}`/`{{height}}`，所以 `M7_IMAGE_SCALE` 对这张图不起作用；需要更省就从 `steps`、`denoise` 和参考图尺寸入手，需要更清晰再加放大节点。

### 本机 Desktop 快速步骤

1. 打开 [Comfy Desktop 官方下载页](https://www.comfy.org/download)，下载 Windows 安装器并运行。
2. 首次启动时选择安装本机 build，不要选择 Cloud；每个 build 至少要有 4.85 GB 可用空间。若安装器提示显卡不受支持，先停止，不要安装大模型。
3. 安装完成后点 **Open ComfyUI**，确认本机 UI 能打开。此时先不要安装视频模型；下一步再选小型图片模型并测试能否生成一张图。
4. 在 ComfyUI 工作流里配置 M7 要用的占位符并实际跑通，再选择 `File → Export Workflow (API)` 导出 JSON。API JSON 与普通 `Save` 的 UI 工作流格式不同，具体菜单随版本可能略有变化。
5. 配置 `backend/.env` 的 `COMFYUI_BASE_URL` 为后端可以访问的服务地址（本机默认通常为 `http://127.0.0.1:8188`），重启后端；然后按下方步骤发布工作流。不要把模型文件、工作流或 `.env` 放进 Git。

若使用远程 GPU，可在远程机器安装并运行普通 ComfyUI 服务，再通过该服务商提供的安全隧道让本机后端访问其 API；本适配器目前不支持服务商专有认证，聊天里也不要发送服务密码或密钥。

## 先确认设备，再选择安装方式

本机确认到专用显存约 1 GB、共享显存约 15.4 GB。图片和视频模型资源需求不同，以所选模型官方说明为准；共享显存不等于同等速度的显存。若 Desktop 无法使用当前 AMD GPU，ComfyUI 官方 AMD Portable 支持 CPU 启动参数，但 CPU 生图只适合验证安装与 API 连通，不适合日常商品图片和视频生产。

建议先了解远程 GPU 的按时费用、磁盘费用和停止计费规则，再自行决定是否开通。当前没有创建任何付费资源，也没有下载大型模型。

官方入口：[ComfyUI](https://www.comfy.org/)、[官方文档](https://docs.comfy.org/)、[源代码与安装说明](https://github.com/Comfy-Org/ComfyUI)。按官网当前说明选择与你的显卡兼容的安装方式；不要将 NVIDIA 专用安装包直接套到 AMD/Intel 设备。

## 方案 A：远程 GPU（本机硬件不足时优先考虑）

1. 选择允许运行 ComfyUI、具有持久磁盘的 GPU 实例。先看模型的显存、驱动与许可要求，再选择实例。
2. 按服务商说明进入终端，确认 GPU 驱动可用。安装官方 ComfyUI 或采用可追溯的官方兼容镜像。
3. 安装一个你有权使用的图片 checkpoint。先选择官方示例能使用的模型，不一次安装很多模型。
4. 启动 ComfyUI，在服务商提供的访问入口打开界面。保存后端可访问的地址；浏览器页面入口和 API 地址可能不同，需要实际验证。
5. 通过服务商的安全访问方式或 SSH 隧道连接；如果使用本地端口转发，则项目地址可以是 `http://127.0.0.1:8188`。隧道主机、账号和端口以你的实例信息为准。
6. 在 ComfyUI 自身界面成功生成一张真实图片，再连接 CrossPilot。记录实际 checkpoint 文件名。
7. 图片跑通后，再安装与现有环境兼容的视频模型和节点。先在 ComfyUI 里用官方示例跑通一次视频，确认能输出 MP4。
8. 保存视频工作流的 **API 格式 JSON**；普通界面工作流的 `nodes/links` 格式不能直接提交 `/prompt`。菜单名称以安装版本为准，通常需要开启开发者/API 导出选项。

需要给我的信息：服务地址、图片 checkpoint 名称、视频模型名称、API 格式工作流在 `D:\ai` 中的路径。不需要在聊天发送服务密码或密钥。如果服务要求认证，需要在本机安全配置认证后再联调；当前适配器还未实现服务商专有认证。

## 方案 B：本机安装

1. 确认 GPU 型号、专用显存、系统版本和可用磁盘。
2. 从官网选择明确支持该硬件的桌面版、便携版或手动安装方式；按该版本安装说明完成驱动与运行环境准备。
3. 将程序安装在独立目录，例如 `D:\ComfyUI`，不要把模型放进 Git 仓库。
4. 将图片 checkpoint 放入安装说明指定的 `models/checkpoints` 目录，重启或刷新模型列表。
5. 启动后打开程序显示的实际地址。常见默认地址是 `http://127.0.0.1:8188`，以启动日志为准。
6. 使用与模型匹配的完整工作流，在 ComfyUI 界面先生成一张图。
7. 视频需要额外模型与工作流，成功输出视频后导出 API JSON。不要只安装图片模型就认为视频功能也可用。

## 连接 CrossPilot

1. 本地业务库记录曾升级到 `0005_m7_media_bytes`；公开商品价格字段在 `0006_public_product_prices` 增量迁移中调整。换机器部署时，在 `backend` 执行 `.venv\Scripts\python.exe -m alembic upgrade head`，不要只停在 `0005`。
2. 使用官方 Cloud 时按上方配置密钥。使用普通 ComfyUI 时，在本机 `backend/.env` 设置 `COMFYUI_BASE_URL` 为可访问的 API 地址，`COMFYUI_IMAGE_CHECKPOINT` 为实际文件名。
3. 保持 `M7_ENABLE_DEMO_DATA=false`。正式环境用 `M7_ENV=production`，禁止演示角色头，使用真实账号登录。
4. 重启后端使配置生效。先通过现有账号登录，再打开后端 Swagger `/docs`。
5. 用有 `m7:rule:maintain` 权限的账号调用 `POST /api/v1/orgs/{org_id}/m7/workflows`，发布你已在 ComfyUI 跑通的 API 图。当前必须发布完整 API JSON，不能传 `null`。

下面只展示请求结构，`api_graph` 必须替换为你实际跑通的完整节点对象：

```json
{"purpose":"MAIN_IMAGE","version":"1.0.0","api_graph":{"...":"ComfyUI API format graph"}}
```

将示例中的 graph 替换为你实际跑通的 API 格式工作流。服务按用途检查以下占位符，并在提交前替换：

| purpose | 必需占位符 | 作用 |
|---|---|---|
| `MAIN_IMAGE` | `{{prompt}}`、`{{reference_image}}` | 参考图驱动 1+4 套图；`reference_image` 应进入图工作流的 LoadImage 节点 |
| `IMAGE_EDIT` | `{{prompt}}`、`{{reference_image}}`、`{{image}}`、`{{mask}}` | 单图重绘和局部精修；工作流将 `{{mask}}` 接入 `LoadImage` 的 MASK 输出，遮罩白色为重绘区、黑色为保留区 |
| `SHORT_VIDEO` | `{{prompt}}`、`{{image_0}}`…`{{image_4}}` | 使用 M7 已选套图生成完整 15 秒视频 |
| `VIDEO_SEGMENT` | `{{prompt}}`、`{{image}}`、`{{duration_sec}}` | 生成指定长度的单段 MP4；后端用本机 FFmpeg 保留原片其他片段 |

通过后端 Swagger `/docs` 的授权 API 发布工作流。`api_graph` 使用 API 节点对象。普通 ComfyUI 使用文件名引用上传图片，官方 Cloud 使用素材引用对象，所以图片占位符必须独占对应的节点输入。

6. 用创作账号在 M0 填写真实商品信息、`data_source=INTERNAL` 和可追溯来源凭据；不要把内置 SKU 改成真实来源而不核实。然后到 M7 图片页上传有权使用的商品实拍参考图。
7. 本机安装 FFmpeg 和配套 ffprobe，并确保 `FFMPEG_BIN` 可执行（默认 `ffmpeg`）。分镜重做会用二者验证片段时长并合成回原视频。
8. 到 M7 逐项提交图片、视频和分镜任务。任务面板显示与同步已保存任务；只有真实媒体字节入库后才成功。
9. 检查生成商品外观、图片 IPTC、视频比例/时长、分镜替换前后片段；随后独立合规检查、人工审批、导出。生成结果不等于政策审查或自动发布。

## 首次真实商品需要准备什么

| 资料 | 要求 |
|---|---|
| SKU、名称、品牌 | 自己实际经营或有权使用的商品；缺失品牌可以留空 |
| 平台与目标语言 | 明确站点；确定性草稿保留目录原文，不承诺自动翻译 |
| 规格、卖点、配件、质保 | 来自供应商规格表、商品档案或真实店铺资料，未知不编造 |
| 来源凭据 | 商品链接或内部档案编号，可追溯到原始资料 |
| 参考图 | 有使用权的实物图片文件；从 M7 图片页上传，链接不会被服务端自动抓取 |
| 审批账号 | 与创作人不同的账号，按组织授权 |

当前尚未在真实商品上完成媒体验收。本机 ComfyUI 工作流、模型和 FFmpeg 链路仍需按以上步骤配置并实测；全量自动测试使用隔离测试库与 ComfyUI mock，不代表真实生成成功。

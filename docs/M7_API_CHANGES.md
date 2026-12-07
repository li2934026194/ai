# M7 本轮接口与迁移变更

模型配置更新：文案润色改读 CONTENT_LLM_API_KEY/BASE_URL/MODEL/JSON_MODE，按用户提供的第三方 https://stariver.top/v1 和 deepseek-v4-pro 配置默认值；不再读取百炼Key。页面使用通用模型名称。当前模型/接口与已有结果匹配才复用结果。未做真实调用；新配置说明见 M7_DEEPSEEK_SETUP.md。

历史 Qwen 接入记录：新增 `POST /copy/jobs/{job_id}/polish`，需要创作权限。当前接口行为仍适用，但 provider 已改为 `CONTENT_LLM_*` 配置；请勿再按百炼 Key 配置。具体见 [M7_DEEPSEEK_SETUP.md](M7_DEEPSEEK_SETUP.md)。

2026-12-03 第一步补充：商品来源支持 OPEN_PUBLIC，必须提供来源凭据；M7 可读取公开资料用于内容测试，界面区分公开/内部/待核实。迁移 0006_public_product_prices 允许未知商品美元售价和成本为 NULL。已将来源档案中的五款 Amazon 商品追加到本机 org_demo，SKU 为 AMZ-加ASIN；重复运行 `python -m scripts.import_public_m7_products` 只跳过已有 SKU，不覆盖任何原记录。图片只记录公开链接，不表示已取得再发布许可。原五个 UNVERIFIED 商品仍不可生成。

2026-12-03。当前实现前缀仍为 `/api/v1/orgs/{org_id}/m7`，JSON 包装仍为 `code/message/data/trace_id`。这是现有实现契约，不声称已实现所有目标 OpenAPI 条目。

| 操作 | 实现行为 |
|---|---|
| POST /copy/generate | 五组目录事实文案；返回复核标记和翻译待确认；未核实来源 422；同幂等键不同请求 409 |
| POST /images/batch | 202；要求已保存商品参考图和含 prompt/reference_image 的已发布工作流，持久化 5 个 ComfyUI 任务 |
| POST /videos/generate | 要求完整三段 15 秒分镜、五张已选套图和含图像占位符的真实视频工作流；202 返回 ComfyUI 排队任务 |
| POST /jobs/{job_id}/sync | RUNNING/SUCCEEDED/FAILED；生成媒体实际字节入库后才 SUCCEEDED；重复同步复用素材；需要创作权限 |
| GET /jobs?sku=... | 按组织返回最近 50 项任务，供刷新后继续同步 |
| POST /workflows | 规则维护权限；purpose=MAIN_IMAGE/IMAGE_EDIT/SHORT_VIDEO/VIDEO_SEGMENT；校验 API 图用途占位符，创建新版本并发布，不覆盖旧图 |
| GET /media/{media_id} | 组织与身份校验后直接返回媒体字节，验证 MIME、长度、哈希；优先数据库字节，兼容旧文件记录 |
| POST /m0/products | 新增 data_source=UNVERIFIED/INTERNAL/MOCK、source_reference；INTERNAL 必填来源凭据；不自动把旧商品认定真实 |
| POST /videos/generate | `use_m7_copy=true` 时，必须已有采纳的 M7-1 标题或卖点；提示包含提交的分镜文字、运镜与视频风格 |

现有生成幂等头是 `X-Idempotency-Key`；尚未全面切换为目标设计的标准头。真实视觉任务不回退演示引擎。

数据库增量版本 `0005_m7_media_bytes`：媒体 file_data BYTEA、工作流 org_id、商品来源两字段、m7_agent_runs。旧媒体 file_data 可空仅用于兼容待回填记录；新任务必须写字节。升级不删除原业务记录。本机 PostgreSQL 已执行升级；测试产生的合成数据只在隔离临时 SQLite 中。

生产环境禁止演示身份头；Bearer 请求按当前数据库账号状态和角色校验。前端登录保存会话令牌；受保护媒体先通过带身份请求获取 Blob。品牌/店铺细粒度授权、并发幂等抢占、任务租约、提交中断补偿和 ComfyUI 池/自动重试仍需进一步实现与验证，不能标为完整生产交付。

## 2026-12-04：文案模型和真实视觉工作流收尾

- 文案润色读取 `CONTENT_LLM_API_KEY / CONTENT_LLM_BASE_URL / CONTENT_LLM_MODEL / CONTENT_LLM_JSON_MODE`。当前示例值见 `backend/.env.example`，以 [DeepSeek 配置说明](M7_DEEPSEEK_SETUP.md) 为准；旧 Qwen/百炼文案说明已标为过期。
- 润色会保存 FAQ 快照，要求任务已成功且五组素材完整；保存前一次性锁定并比对五组版本。人工编辑过的内容不再被误判为可复用的润色结果。
- ComfyUI 状态按组织区分图片/视频工作流；自定义 API 工作流必须包含 `{{prompt}}`，不再把“仅填了服务地址”描述成可生成。
- `POST /images/reference` 接收用户授权的 PNG/JPEG/WebP（最大 15 MB），校验后以 BYTEA 保存；上传参考图成为该 SKU/站点的当前版本。公开商品 URL 不会被服务端抓取。
- `POST /images/batch` 要求已有商品参考图和 `MAIN_IMAGE` ComfyUI API 工作流；工作流需包含 `{{prompt}}`、`{{reference_image}}`。五个任务各自提交并持久化 prompt id，只有五张都通过 IPTC 和真实字节校验后才替换已选套图。
- 单图重绘/局部精修以 `202 Accepted` 返回任务；要求 `IMAGE_EDIT` 工作流包含 `{{prompt}}`、`{{reference_image}}`、`{{image}}`、`{{mask}}`。精修遮罩为与原图等尺寸的 PNG，上传前转换为 ComfyUI `LoadImage` 可读取的 alpha 遮罩（白色重绘、黑色保留）；重绘会用全白遮罩。任务完成前不更改已选图，成功后增加版本并返回修改前媒体地址用于对比。
- `POST /videos/generate` 要求三段分镜索引恰为 0/1/2、总时长为 15 秒，且需完整已选 1+4 图片。`SHORT_VIDEO` 工作流必须包含 `{{prompt}}` 与 `{{image_0}}`…`{{image_4}}`，生成结果经本机 ffprobe 检查为 15 秒、9:16 MP4 后才能入库。
- 分镜重做现为异步 ComfyUI 任务：组织需发布 `VIDEO_SEGMENT` 工作流（`{{prompt}}`、`{{image}}`、`{{duration_sec}}`）；ComfyUI 返回对应长度片段后，本机 FFmpeg/ffprobe 将该段替换进原视频，其余时间段保留。媒体或时长校验失败时不切换已选视频。
- A+ 组装现在要求已采纳标题、五点和描述以及五张有效图片；不再使用虚构默认文案或静态占位图片。同一幂等键与请求返回原 A+ 素材，不同请求返回 409。
- ComfyUI 地址、实际工作流/模型、FFmpeg/ffprobe、本机真实媒体和账号流程仍未做本轮实机验收；API 能力不代表远程服务配置正确。
- 视频提交提示现在包含用户配置的分镜文字、运镜、风格、配音与配乐要求；开启引用 M7-1 时，从已采纳的标题/卖点读取事实。模型工作流、外部服务可达性和生成结果仍须在真实 ComfyUI 环境验证。


## 文案工作台三方案与翻译预览（2026-12-05）

- `POST /copy/generate`：新生成任务每个文案槽位返回 3 个候选方案；`copy_bullets` 的每个方案仍包含五点卖点。旧任务保留原记录。
- `POST /copy/jobs/{job_id}/polish`：仅接受完整的 3 方案新任务，返回 `variants` 和 `reused`；同模型的已润色结果继续幂等复用。
- `POST /copy/assets/{asset_id}/translate-preview`：需要 `m7:content:read`，按素材 ID 返回 `{asset_id, version, translation_zh}`。中文仅供学生按需查看，不写回 `content_json`、采纳字段或导出包。
- 前端四个核心槽位同页纵向展示；每个槽位保留独立重新生成、润色和局部编辑入口。

## 四板块一键生成与采纳确认（2026-12-05）

- 前端蓝色入口依次调用四个核心槽位的 `POST /copy/generate` 与 `POST /copy/jobs/{job_id}/polish`，每槽位返回 3 个纯英文候选；不自动采纳。页面显示 1/4–4/4 进度，单槽位重新生成保留。
- 模型润色返回含中文字符时阻断；`copy_bullets` 每个方案必须是五条独立英文卖点。商品目录元数据（ASIN、来源日期、核实范围等）不再拼入事实草稿。
- 采纳后在板块内选择是否局部修改；修改经现有 `PUT /copy/assets/{asset_id}` 保存与扫描。选定英文在上，按版本缓存的只读中文翻译在下；旧中英混合素材标记为待替换。

- `GET /copy/candidates?sku=...&platform=...`：只读返回每个核心槽位最近完成模型润色的 3 个英文候选；用于页面刷新或前端等待超时后恢复已完成的润色结果。
- 文案生成和润色请求单独使用 120 秒前端超时；进度区分本地事实草稿与模型润色，避免 45 秒断开后重复花费。

- 后台搜索词使用独立提示词：仅输出小写、空格分隔的通用英文词组；服务端拒绝换行、标点、重复词、品牌名和超过 249 UTF-8 字节的结果。模型输入剔除 ASIN、SKU、型号、来源时间及核实备注等目录元数据。

## 图片试生成与媒体质量闸门（2026-12-05）

- `POST /images/batch` 新增可选 `image_count`（1–5）。未传时沿用 `M7_IMAGE_BATCH_COUNT`；显式传入时仍受该环境变量的上限约束。响应含实际 `expected_count`。`image_count=1` 只更新 `img_0`，其余已选附图保留。美国站多图批量生成前要求实物参考图最长边至少 1000 像素；低分辨率参考图只允许单张试验，避免无效批量扣费。
- `GET /engines/status` 新增 `video_segment_mode`，前端据此检查实际需要的 `VIDEO_SEGMENT` 或 `SHORT_VIDEO` 已发布工作流；未就绪时禁用生成按钮。此状态只表示配置存在，不代表真实工作流已跑通。
- 美国站 `POST /compliance/check` 沿用五项检查结构，但图片项增加真实字节解码、最长边 1000 像素的内部发布门槛，以及主图四角近白和主体最长方向约 85% 的自动筛查；文案项拒绝中文字符；交付物项要求 M7 的 15 秒 MP4 预览至少 720×1280、9:16。自动筛查不替代实物一致性与平台人工审核。
- 视频提示只发送英文屏幕文字；`sub_cn` 仅保留为界面预览数据。美国站 `sub_en` 含中文或已采纳的标题/卖点含中文时阻断。视频风格与配音选项转换为英文提示，分镜模式不再把三段脚本重复塞入每一段提示。
- `vid_15s` 是 M7 的 15 秒制作预览。目标为 Amazon Shoppable video 时，须另按该入口实际时长与审核规则制作上架版本，不得把 M7 预览直接标为可发布。Comfy Cloud 当前接口没有可靠的任务实际积分回执；`image_count` 只能限制单次任务数，100 积分总预算仍需对照账户消费流水人工核销。

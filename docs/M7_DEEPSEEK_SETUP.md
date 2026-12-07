# 第三方 DeepSeek 文案模型配置

2026-12-04 已用真实 Key 实测跑通：四组核心文案（标题/五点/描述/后台词）都完成了"事实草稿 → 模型润色 → 入库 → 采纳"的闭环，结果里的 `model` 字段记录为 `deepseek-v4.1-flash`。

打开 backend/.env，保留数据库等已有配置，新增或更新：

```dotenv
CONTENT_LLM_API_KEY=在这里填写该第三方平台的Key
CONTENT_LLM_BASE_URL=https://stariver.top/v1
CONTENT_LLM_MODEL=deepseek-v4.1-flash
CONTENT_LLM_JSON_MODE=true
CONTENT_LLM_DISABLE_THINKING=true
```

不要把 Key 发到聊天或提交 Git。

## 实测踩到的三个坑（都已修在代码/配置里）

1. **模型 ID 必须用该 Key 分组里真实存在的**。`GET /v1/models` 实测只返回 `deepseek-v4-flash` 和 `deepseek-v4.1-flash`；`deepseek-v4-pro` / `deepseek-chat` 都返回 404 `model_not_found`（"not available for this group"）。
2. **这是推理模型，必须关掉思考**。开思考时 `completion_tokens` 全被 `reasoning_tokens` 吃掉，`finish_reason=length`、`content` 为空，润色会报 M7-5033。请求体加 `"thinking": {"type": "disabled"}` 后 reasoning=0、正文正常；对应开关 `CONTENT_LLM_DISABLE_THINKING=true`。
3. **长文案要给足 max_tokens**。五组 `copy_desc` 会把 3000 token 撑爆导致 JSON 截断，代码已对 `copy_desc` 单独放宽到 6000。

另外：目标语言现在直接写进系统提示词（"Write every one of the five variants in {lang}"），不再只依赖请求体里的 `lang` 字段——否则模型会照着中文事实原稿输出中文。

## 行为说明

- 生成：`POST /copy/generate` 先用商品事实确定性生成五组原稿并入库（`orig_content_json` 不覆盖）。
- 润色：`POST /copy/jobs/{job_id}/polish` 才调用第三方模型，把商品事实与草稿发到 stariver.top，按该平台规则计费；结果写回 `content_json`，同时记录 `model`、`provider_base_url`、`version+1`、`AI_POLISHED` 和合规扫描结果。
- 重复润色：同一模型同一接口地址会直接返回 `reused=true`，不重复计费。
- 数字增补和未提供的认证/功效承诺由 `check_output` 拦截（M7-4223），事实原稿保留。

## 排错

| 现象 | 处理 |
|---|---|
| 401 | Key 无效或地域不匹配 |
| 403 | 模型权限不足 |
| 404 | 地址或模型 ID 不对（先 `GET /v1/models` 看可用列表） |
| 429 | 余额/频率限制 |
| M7-5033 且 raw_excerpt 为空 | 多半是思考模式没关，检查 `CONTENT_LLM_DISABLE_THINKING` |
| M7-5033 且 raw_excerpt 是截断的 JSON | 该槽位输出过长，调大 max_tokens |

数字/部分承诺筛查无法完全识别误译和幻觉，采纳前必须人工核对。旧 `M7_QWEN_SETUP.md` 为旧接入说明，以本文为准。

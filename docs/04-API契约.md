# 04 API 契约

Base：`/api`。全部 JSON，时间 ISO-8601 UTC。登录态走 HttpOnly Cookie，前端不接触 token。

## 4.0 通用约定

**成功**：直接返回资源对象或数组。
```json
{ "id": "j_01J...", "status": "succeeded" }
```

**失败**：统一错误信封。
```json
{
  "error": {
    "code": "PROVIDER_AUTH",
    "message": "上游返回 401：invalid token",
    "detail": { "provider_id": 1, "upstream_code": 401 }
  }
}
```

**分页**：`?page=1&size=20`，返回 `{"items":[],"total":0,"page":1,"size":20}`。

**鉴权**：除 `/auth/login` 外全部需要会话 Cookie。未登录返回 401 `AUTH_REQUIRED`。

## 4.1 认证

### POST /api/auth/login
```json
{ "username": "admin", "password": "********" }
```
200：`Set-Cookie: vtp_session=...; HttpOnly; SameSite=Lax; Path=/`
```json
{ "user": { "id": 1, "username": "admin", "display_name": "管理员", "role": "admin", "must_change_password": true } }
```
错误：401 `AUTH_FAILED`；423 `ACCOUNT_LOCKED`（5 分钟内失败 5 次，锁 10 分钟）。

### POST /api/auth/logout
清 Cookie，204。

### GET /api/auth/me
返回当前用户。

### POST /api/auth/password
```json
{ "old_password": "...", "new_password": "..." }
```
204。新密码 ≥ 8 位，且不能与旧密码相同。

## 4.2 用户（admin）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/users` | 列表 |
| POST | `/api/users` | 建号 `{username, display_name, role, password}` |
| PATCH | `/api/users/{id}` | 改角色、停用、重置密码 |
| DELETE | `/api/users/{id}` | 逻辑停用，不物理删 |

规则：不能停用自己；最后一个 admin 不能降级或停用。

## 4.3 平台与模型（admin）

### GET /api/providers
```json
[{
  "id": 1, "name": "百度VOD", "protocol": "baidu_vod",
  "base_url": "https://vod.gz.baidubce.com",
  "api_key_tail": "yj1a", "concurrency": 3, "timeout_s": 900,
  "enabled": true, "models": 2
}]
```

### POST /api/providers
```json
{
  "name": "百度VOD", "protocol": "baidu_vod",
  "base_url": "https://vod.gz.baidubce.com",
  "api_key": "vod-v3/...", "concurrency": 3, "timeout_s": 900
}
```
密钥用 Fernet 加密存库，响应只回尾号。

`GET /api/providers?modality=video|text` 只列出视频生成或代码生成平台；每个平台返回 `modality` 字段。
`GET /api/providers/protocols` 列出可选协议，每项带 `modality`、默认鉴权头和接口路径。已有平台不能在视频生成和代码生成之间切换协议。

### DELETE /api/providers/{id}、DELETE /api/models/{id}
仅 admin。彻底删除平台（连同它的所有模型）或单个模型，以及它们的全部记录：视频任务（含生成的文件、质检、评审）、文本任务（含 SVG 评分）、榜单成绩；删完后没有任何任务的批次一起删。不能恢复。返回删除数量 `{"jobs", "text_jobs", "scores", "batches", "files"}`。还有任务在运行时返回 409，先取消相关批次。只想暂时不用时改用 `PATCH` 传 `{"enabled": false}` 停用。（2026-12-18 前这两个 DELETE 是停用。）

### POST /api/providers/{id}/probe
发一个最小合法请求（或只做鉴权探测），返回：
```json
{ "ok": true, "latency_ms": 320, "message": "鉴权通过" }
```
失败时 `ok=false` 并带 `error.code`。

代码生成平台的连通测试先请求模型列表（`GET /v1/models`），能解析出 `{"data": [...]}` 时返回 `models`；拿不到列表时用第一个已启用模型发一条极小的对话。返回的不是 JSON（例如网关的网页）时报 `UNEXPECTED_RESPONSE`。

### 模型管理

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/providers/{id}/models` | 列表 |
| POST | `/api/providers/{id}/models` | 新增 |
| PATCH | `/api/models/{id}` | 修改 |
| DELETE | `/api/models/{id}` | 彻底删除（admin），见下 |

```json
{
  "alias": "Seedance 1.0 Pro 720p",
  "upstream_model": "<上游真实模型名>",
  "price_per_run": 3.5,
  "price_unit": "run",
  "ratios_json": ["16:9", "9:16", "1:1"],
  "durations_json": [5, 10],
  "resolutions_json": ["720p", "1080p"],
  "param_style": "body"
}
```

## 4.4 提示词库

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/prompts?category=` | 列表 |
| POST | `/api/prompts` | 新增；可带 `references`、`ratio`、`duration`、`resolution` |
| POST | `/api/prompts/from-job` | 把一次生成的提示词、素材和规格存入：`{job_id, title, category?}` |
| PATCH | `/api/prompts/{id}` | 修改 |
| DELETE | `/api/prompts/{id}` | 删除 |

## 4.5 批次

### POST /api/batches
```json
{
  "name": "1205 口红A组",
  "targets": [
    { "provider_id": 1, "model_ids": [1] },
    { "provider_id": 2, "model_ids": [5] }
  ],
  "prompt": "年轻女性在落地窗前试用口红，自然光，特写……",
  "ratio": "16:9",
  "duration": 5,
  "resolution": "720p",
  "count": 1,
  "seed": null,
  "options": { "watermark": false, "first_frame_asset_id": null }
}
```
201：
```json
{
  "batch_id": "b_01J...",
  "job_count": 2,
  "estimated_cost": 7.0,
  "estimated_seconds": 240
}
```
校验规则：
- `prompt` 1–2000 字；
- `ratio/duration/resolution` 必须在每个目标模型的能力列表内，否则 422 并指出哪个模型不支持；
- `count` 1–5；
- 同一批次内组合去重。

### GET /api/batches
分页，支持 `status`、`created_by`、`q`。

### GET /api/batches/{id}
```json
{
  "batch": { "id": "b_...", "name": "...", "status": "running", "created_at": "..." },
  "summary": { "total": 2, "pending": 0, "running": 1, "succeeded": 1, "failed": 0, "cost": 7.0 },
  "jobs": [ { "id": "j_...", "status": "succeeded", "verdict": "green", "thumb_url": "/api/assets/a_.../thumb" } ]
}
```

### POST /api/batches/{id}/cancel
取消所有非终态任务。

### POST /api/batches/{id}/retry-failed
把 failed/timeout 重新置为 pending，`retry_count` 不变。

## 4.6 任务

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/jobs?batch_id=&status=&provider_id=` | 列表 |
| GET | `/api/jobs/{id}` | 详情，含 assets / inspection / review |
| POST | `/api/jobs/{id}/retry` | 单条重试 |
| POST | `/api/jobs/{id}/cancel` | 单条取消 |
| GET | `/api/jobs/{id}/raw` | 原始请求/响应（admin） |

详情响应：
```json
{
  "id": "j_...", "status": "succeeded", "provider": "百度VOD", "model": "Seedance 1.0 Pro 720p",
  "prompt": "...", "ratio": "16:9", "duration": 5, "resolution": "720p",
  "latency_ms": 187000, "cost": 3.5,
  "assets": [{ "id": "a_...", "kind": "video", "url": "/api/assets/a_.../file", "width": 1280, "height": 720, "duration_ms": 5000, "fps": 24, "bit_rate": 4200000, "sha256": "..." }],
  "inspection": { "verdict": "yellow", "score": 78, "checks": [] },
  "review": { "dims": { "quality": 4, "motion": 3, "consistency": 4, "usable": 3 }, "comment": "动作偏快" }
}
```

## 4.7 资源文件

### GET /api/assets/{id}/file
返回视频，支持 `Range`，用于拖动进度。`Content-Type: video/mp4`，`Accept-Ranges: bytes`。
未登录 401；非本人批次按角色放行（v1 全团队可见）。

### GET /api/assets/{id}/thumb
封面 JPEG，宽度 480。

## 4.8 评分

### POST /api/jobs/{id}/review
```json
{
  "dims": { "quality": 4, "motion": 3, "consistency": 4, "usable": 3 },
  "comment": "第 2 秒手部有轻微形变"
}
```
每维 1–5；同一用户重复提交为更新。

## 4.9 SSE

### GET /api/events?batch_id=b_...
```
event: job.updated
data: {"job_id":"j_...","status":"running","elapsed_ms":42000,"verdict":null}

event: batch.updated
data: {"batch_id":"b_...","status":"done","summary":{...}}

event: ping
data: {}
```
实现：服务端每 1 秒查 `updated_at > last_seen` 的 job，最多推 50 条；15 秒无事件发 ping。前端 `EventSource`，断线自动重连并用 `Last-Event-ID` 或全量刷新兜底。

## 4.10 榜单

### GET /api/stats/providers?days=30
```json
[{
  "provider_id": 1, "name": "百度VOD",
  "jobs": 120, "succeeded": 115, "success_rate": 0.958,
  "p50_ms": 165000, "p95_ms": 240000,
  "avg_cost": 3.5, "red_rate": 0.06, "yellow_rate": 0.18,
  "avg_review": 3.7
}]
```

## 4.11 导出

### GET /api/batches/{id}/export.xlsx
列：任务 ID、平台、模型、提示词、比例、时长、分辨率、状态、耗时、成本、实际宽高、实际时长、码率、编码器、SHA256、检测结论、红灯项、四维评分、备注。

## 4.12 代码生成模型测评

接口路径沿用 `/api/text/*`（代码里统称 text），需登录。

### GET /api/text/suites
可用题库列表。格式错误的私有题库也会列出，带 `error` 说明原因。有能用的私有题库时不列内置题库（`builtin: true`），新建测评和榜单里只看得到正式题库；按 ID 直接用内置题库不受影响。
```json
[{
  "id": "default", "name": "默认题库", "version": "a002498e50b4", "builtin": true,
  "items": {"fingerprint": 8},
  "tiers": [{"key": "quick", "label": "快速", "calls_per_model": 10}]
}]
```

### GET /api/text/suites/{id}/probes

挑题测用的题目列表：`probe_id, category, title, type, difficulty, samples, quick, full`，不含题面和答案。

### GET /api/text/targets
按标准模型分组列出代码生成模型，标出每组的参照通道，以及每个通道在各题库版本、档位下最新一次成绩的时间（新建页据此提示「不必重跑」）。
```json
[{
  "canonical_model": "deepseek-v3",
  "reference": {"provider_model_id": 2, "label": "参照平台 / DeepSeek V3", "tier": "A"},
  "models": [{"id": 3, "alias": "DeepSeek V3", "provider_name": "某中转", "enabled": true, "is_reference": false,
              "scores": [{"suite_id": "default", "suite_version": "f21bd99b1742", "tier": "full", "created_at": "..."}]}]
}]
```

### POST /api/text/batches
```json
{ "name": "", "model_ids": [3], "suite_id": "default", "tier": "quick" }
```
返回：
```json
{ "batch_id": "tb_...", "job_count": 18, "channels": 2, "references": 1, "estimated_cost": 0.009, "suite_version": "a002498e50b4" }
```
**只跑勾选的通道**，不再自动带参照。勾选的通道里标了参照（A、B 级）的，记为本批次的参照，跑完就是新的原厂基准，`references` 是它们的个数。不支持思考的模型跳过思考题。

`tier` 可选题库定义的档位，以及两个内置档位：`draw`（绘图：只画全部 SVG 题，每题画一张；不算能力分、不写 `text_scores`、没有真伪结论，画的图进榜单画廊）和 `calibrate`（校准：每题 1 次；完整档的代码题写了 `tags` 时只跑完整档那些题，否则跑全部代码题）。校准批次不分参照，`references` 为 0。

`tier` 传 `picked` 时用 `probe_ids` 指定题目，其他档位不能带。

### GET /api/text/batches
分页列出代码生成批次，字段同视频批次列表，另有 `suite_id`、`tier`。视频的 `/api/batches` 不再返回代码生成批次。

### GET /api/text/batches/{id}
报告：批次进度和每个通道的结果。
```json
{
  "id": "tb_...", "status": "done", "total_jobs": 18, "finished_jobs": 18,
  "channels": [{
    "provider_name": "某中转", "alias": "DeepSeek V3", "is_reference": false,
    "compared_with": {"label": "参照平台 / DeepSeek V3", "tier": "A"},
    "fingerprint": {
      "level": "warn",
      "tokenizer": {"status": "offset", "offset": 9, "note": "每段都比参照多 9 个 token，疑似被注入了系统提示词", "items": []},
      "reasoning": {"status": "skipped"}, "cache": {"status": "suspect"}, "model_name": {"status": "ok"}
    },
    "perf": {"ttft_p50_ms": 209, "ttft_p90_ms": 219, "speed_p50_tps": 90.9, "error_rate": 0.0, "cost": 0.0016},
    "usage_check": {"status": "ok", "ratio": 1.0},
    "reasoning_unflagged": false, "capped_jobs": 0
  }]
}
```
`fingerprint.level`：`ok` 正常 / `info` 提示 / `warn` 可疑 / `bad` 异常。

有代码题时，每个通道多一个 `code` 字段：
```json
"code": {
  "score": 80.0, "items_graded": 5, "items_total": 5, "samples": 10,
  "by_type": {"bugfix": 75.0, "algo": 75.0, "modify": 100.0},
  "by_difficulty": {"medium": 100.0, "hard": 50.0},
  "statuses": {"ok": 10, "error": 0, "timeout": 0, "crash": 0, "no_code": 0, "reasoning_exhausted": 0, "upstream_timeout": 0}, "truncated": 0,
  "items": [{"probe_id": "code/lru-cache", "type": "bugfix", "difficulty": "hard", "samples": 2, "rate": 0.5}]
}
```
`score` 是各题通过率的平均（0 到 100）；调用失败的不计入，但上游超时（`UPSTREAM_TIMEOUT`）按 0 分计入，次数在 `statuses.upstream_timeout`；工具调用题的次数在 `tools.upstream_timeouts`。

有工具调用题时多一个 `tools` 字段：
```json
"tools": {
  "score": 66.7, "items_graded": 6, "items_total": 6, "samples": 12,
  "by_type": {"single": 100.0, "parallel": 0.0, "multi_turn": 0.0, "no_tool": 100.0},
  "failed_checks": {"format": 2, "tool": 2},
  "items": [{"probe_id": "tools/track-order", "type": "multi_turn", "samples": 2, "rate": 0.0}]
}
```
`failed_checks` 的键：`format` 没调用或参数不是 JSON / `tool` 工具选错或多调 / `schema` 不符合参数定义 / `args` 参数值不对 / `no_call` 不该调用却调用 / `answer` 最终回答不对。

有长上下文题时多一个 `long_context` 字段：
```json
"long_context": {
  "score": 66.7,
  "lengths": [{"length": "32k", "target_tokens": 32000, "prompt_tokens": 15000, "ratio": 0.469, "rate": 0.333,
               "positions": {"start": 0.0, "middle": 0.0, "end": 1.0}, "errors": {}}],
  "effective": {"length": "8k", "tokens": 8000},
  "truncation": {"length": "32k", "target_tokens": 32000, "prompt_tokens": 15000, "expected_tokens": 32415, "base_length": "8k"},
  "max_prompt_tokens": 15000
}
```
`length` 为 `8k` 这样的标签，`max` 表示按模型配置上下文长度测的档位；`truncation` 为 `null` 表示没发现截断；`errors` 是调用失败的错误码和次数。

`code`、`tools`、`long_context` 汇总里都有 `ci`：得分的 95% 置信区间 `[下限, 上限]`（按题重抽样，题数不足 2 道时为 `null`）；`long_context` 也有 `items`（每道题的通过率）。

批次结束后（`done` / `partial`），每个通道多一个 `vs_reference`，是和同一标准模型参照的逐类配对比较（参照自身和没有参照的为 `null`）；报告多一个 `comparison`，批次未结束时为 `null`：
```json
"vs_reference": {"tools": {"diff": -50.0, "ci": [-80.0, -20.0], "items": 10, "significant": true, "direction": "lower"}},
"comparison": {
  "tools": {
    "ranking": [{"key": "7", "rank": 1, "tier": 1, "score": 100.0, "ci": [100.0, 100.0], "items": 10, "vs_leader": null}],
    "pairs": [{"a": "7", "b": "9", "diff": 70.0, "ci": [40.0, 100.0], "items": 10, "significant": true, "direction": "higher"}]
  }
}
```
`diff` 是 A 减 B 的平均差（0 到 100 的分数单位），`direction`：`higher` / `lower` / `same`（不显著）/ `unknown`（共同的题不足 2 道）。`key` 是通道的 `provider_model_id`。`pairs` 每对只出现一次，反过来比较时取相反数。

报告里的 `svg_gallery` 是 SVG 绘图题（鹈鹕测试）的画廊，按题分组，组内参照排在最前；没有 SVG 题时为空数组。随时返回，进行中的批次也有：
```json
"svg_gallery": [{
  "probe_id": "svg/pelican-bicycle", "title": "鹈鹕骑自行车",
  "prompt": "Generate an SVG of a pelican riding a bicycle. Make it a looping animation: ...",
  "entries": [{"channel": "7", "job_id": "tj_...", "sample_idx": 0, "status": "succeeded", "valid": true, "animated": true,
               "svg": "<svg xmlns=\"http://www.w3.org/2000/svg\" ...>...</svg>", "error": null,
               "completion_tokens": 1830, "latency_ms": 21500}]
}]
```
`animated`：清洗后的图里有没有动画（SVG 动画元素或 CSS 动画），没画出来时为 null。
`job_id` 是这张图对应的任务，评分用；`rating` / `rating_count` / `my_score` 是所有人的平均分、评分人数和当前用户打的分（没人评过为 `null` / `0` / `null`）。
`svg` 是清洗过的 SVG（已删除脚本、事件属性和外部链接），前端必须用 `<img>` 加 data URL 显示。`valid` 为 `false` 时 `error`：`truncated`（输出被截断）/ `no_svg` / `invalid_xml` / `not_svg` / `doctype` / `too_large`；调用失败时是错误码。

校准批次的报告多一个 `calibration` 字段（其他批次为 `null`）：
```json
"calibration": {
  "thresholds": {"easy": 0.9, "hard": 0.1, "min_spread": 0.3},
  "channels": [{"key": "7", "label": "某中转 / 某模型", "mean": 0.86}],
  "items": [{"probe_id": "code/merge-intervals", "type": "algo", "difficulty": "medium",
             "rates": {"7": 1.0, "8": 0.0}, "mean": 0.5, "spread": 1.0, "stdev": 0.5, "verdict": "keep"}],
  "counts": {"keep": 9, "low_spread": 0, "too_easy": 1, "too_hard": 0, "insufficient": 0}
}
```
`verdict`：`keep` 保留 / `low_spread` 区分度低 / `too_easy` 太简单 / `too_hard` 太难 / `insufficient` 数据不足。

### POST /api/text/batches/{id}/cancel
还没发出的调用不再发送，正在进行的会跑完。

**报告里的基准和真伪结论**：

- `compared_with`：这个通道和谁比较。`source` 为 `batch` 表示本批次带的参照；为 `stored` 表示库里同一题库版本下最新的原厂基准（另有 `batch_id`、`created_at`）；没有基准时为 `null`。参照自身也为 `null`。
- `reasoning_unflagged`：上游返回了思考过程，但模型没勾「支持思考」（输出上限按普通模型给）；`capped_jobs`：输出到上限被截断的回答数。SVG 的 `error` 新增 `reasoning_exhausted`（输出上限全用在思考上，正文为空）。

`verdict`：批次结束后才有，以批次结束时写入 `text_scores` 的为准，之后新增的基准不改变旧报告。参照自身、既没有基准也凑不齐 2 个同模型通道交叉对比的为 `null`。
```json
"verdict": {
  "verdict": "degraded", "label": "降智", "level": "A", "baseline": "参照平台 / DeepSeek V3",
  "categories": {"tools": {"diff": -100.0, "ci": [-100.0, -100.0], "items": 10, "significant": true, "status": "lower"}},
  "evidence": ["工具调用：配对差 -100.0 分（95% 区间 -100.0 到 -100.0，10 道题），显著偏低", "分词指纹一致：没有换成别家的模型"]
}
```
`verdict`：`replaced`（模型被替换）/ `truncated`（上下文被截断）/ `degraded`（降智）/ `suspicious`（可疑）/ `unknown`（无法判定）/ `consistent`（和原厂一致）。`level` 为 `D` 表示和同模型其他通道交叉对比，结论最多到「可疑」。`categories[*].status`：`ok` / `lower`（显著偏低）/ `insufficient`（共同的题不足 10 道）。

### GET /api/text/leaderboard
榜单。参数：`suite_id`（默认 `default`）、`version`（默认最新）、`tier`（默认 `full`）。
```json
{
  "suite_id": "default", "version": "f21bd99b1742", "tier": "full",
  "versions": [{"version": "f21bd99b1742", "scores": 6, "channels": 5, "latest": "..."}],
  "weights": {"code": 0.7, "tools": 0.3},
  "rows": [{
    "key": "7", "score_id": "ts_...", "batch_id": "tb_...", "provider_model_id": 7, "provider_id": 3,
    "provider_name": "某中转", "alias": "DeepSeek V3", "canonical_model": "deepseek-v3", "protocol_label": "...",
    "is_reference": false, "reference_tier": null,
    "categories": {"code": {"score": 70.0, "ci": [40.0, 100.0], "items": 10},
                   "tools": {...}, "long_context": {"score": 55.6, "ci": [...], "items": 9, "effective": {"length": "32k", "tokens": 32000}}},
    "composite": {"score": 66.4, "ci": [43.9, 86.9], "items": 35, "missing": []},
    "perf": {"ttft_p50_ms": 207, "speed_p50_tps": 2000.0, "error_rate": 0.0, "session_cache_rate": 0.87, "cost": 0.5, "cost_per_item": 0.0162},
    "verdict": "truncated", "verdict_label": "上下文被截断", "verdict_level": "A", "verdict_evidence": ["..."],
    "vs_reference": {"overall": {"diff": -33.6, "ci": [...], "items": 35, "significant": true, "direction": "lower"},
                     "code": {"diff": -30.0, "ci": [-60.0, 0.0], "items": 10, "significant": false, "direction": "same"}},
    "created_at": "...", "stale": false, "runs": 1
  }],
  "rankings": {"overall": [...], "code": [{"key": "7", "rank": 3, "tier": 1, "score": 70.0, "ci": [...], "items": 10, "vs_leader": {...}}]}
}
```
**综合分** `composite`：代码 60%、工具调用 20%、竞赛题 20%（`contest`，2026-12-21 起），长上下文不计入，在这张榜实际出现的类别里重新归一（`weights`）。缺任何一类成绩的通道 `score` 为 `null`，`missing` 列出缺的类别，排在最后。区间按类别各自重抽样后加权得到。`rankings.overall` 是综合排名和梯队，`vs_reference.overall` 是综合分的配对比较；行按综合分从高到低排。
每个通道一行，取这张榜下最近一次成绩；`runs` 是这个通道在这张榜下测过几次；`stale` 表示超过 30 天。`vs_reference` 是和同一标准模型原厂基准的配对比较（参照自身和没有基准的为 `null`）。`rankings` 是各类别的排名和梯队，`key` 对应行的 `key`。没有成绩时 `version` 为 `null`、`rows` 为空。

### GET /api/text/leaderboard/drawings?suite_id=
榜单画廊：每个通道在这个题库版本里最近一次画的 SVG（任何档位都算，包括 `draw`）。参数 `suite_id`、`version`（可选，不传用题库当前版本；换版本后旧版本的图不出现）。删除接口 `DELETE` 同样可带 `version`，只删这个版本的图。
```json
{
  "channels": [{"key": "2", "provider_model_id": 2, "provider_name": "参照平台", "alias": "DeepSeek V3", "canonical_model": "deepseek-v3",
                "is_reference": true, "reference_tier": "A", "original": true, "batch_id": "tb_...", "created_at": "...",
                "rating": 4.25, "rated": 2, "reviews": 3}],
  "items": [{"probe_id": "svg/pelican-bicycle", "title": "鹈鹕骑自行车", "prompt": "...", "entries": [...]}],
  "by_rating": ["2", "5", "7"]
}
```
`original` 标出每个标准模型当前的原厂通道（标了参照的，A 级优先），榜单顶部的「原厂基准」用它。`items` 的格式同报告里的 `svg_gallery`。
`rating` 是通道的人工评分：每题第一张图的平均分再取平均（每张图权重相同），没评过为 `null`；`rated` 是评过的图数，`reviews` 是评分总人次。`by_rating` 是按评分从高到低的通道顺序（同分时人次多的在前），没评过的在最后。

### PUT /api/text/jobs/{job_id}/review
给一张 SVG 图打分（T7b）。请求 `{"score": 1..5 或 null, "comment": "可选，最多 500 字"}`；每人每张图一个分，再打覆盖，`score` 为 `null` 撤销自己的评分。返回这张图的最新评分：
```json
{"job_id": "tj_...", "rating": 4.5, "rating_count": 2, "my_score": 5}
```
不是画图题的任务或不存在：404；图没画出来（`valid` 不为真）或分数越界：422。只给人看，不计入能力分。

### GET /api/text/leaderboard/compare?a=&b=
两条成绩（`score_id`）逐类配对比较，另有综合一项 `overall`：`{"a": "...", "b": "...", "categories": {"code": {"diff": 30.0, "ci": [...], "items": 10, "significant": true, "direction": "higher"}}}`。`diff` 是 A 减 B。两条成绩不在同一题库版本时返回 422，不存在时 404。

### DELETE /api/text/leaderboard/scores
仅 admin。参数：`suite_id`、`version`、`tier`、`provider_model_id`。从这张榜删掉这个通道的全部成绩（不只是最新一条，旧成绩不会顶上来），测评记录和报告保留；涉及的批次记下 `stats_json.scores_removed`，之后打开旧报告不会把成绩重新写回。返回 `{"removed": 条数}`，这张榜上没有该通道时 404。

### DELETE /api/text/leaderboard/drawings
仅 admin。参数：`suite_id`、`provider_model_id`。删掉这个通道在该题库画过的全部 SVG 及评分（报告里的画廊也一起没了）。返回 `{"removed": 条数}`，没有图时 404。

### GET /api/text/leaderboard/timeline?suite_id=&canonical_model=&days=

完整档的历次成绩。`canonical_model` 不传取最近测过的模型，传 `__all__` 不限模型；`days` 为 30 / 90 / 180，0 为全部。
返回 `models[]`（最近测过的在前）、`revisions[]{no, at}`（历次改题）、`series[]`（通道 × 思考强度一条线，`points[]` 含 `revision, composite, categories, perf`）。

### GET /api/text/leaderboard/history
参数：`provider_model_id`、`suite_id`、`version`、`tier`（默认 `full`）。返回这个通道在这张榜下的历次成绩，最新在前：`[{"score_id", "batch_id", "created_at", "categories", "verdict", "verdict_label"}]`。用来发现间歇性降智或中转偷偷换了上游。

## 4.13 错误码

| code | HTTP | 含义 |
|---|---|---|
| `AUTH_REQUIRED` | 401 | 未登录或会话过期 |
| `AUTH_FAILED` | 401 | 账号或密码错误 |
| `ACCOUNT_LOCKED` | 423 | 失败次数过多 |
| `FORBIDDEN` | 403 | 角色不足 |
| `NOT_FOUND` | 404 | 资源不存在 |
| `VALIDATION_ERROR` | 422 | 参数不合法 |
| `PROVIDER_AUTH` | 502 | 上游鉴权失败 |
| `PROVIDER_RATE_LIMIT` | 502 | 上游限流 |
| `PROVIDER_QUOTA` | 502 | 余额/配额不足 |
| `PROVIDER_MODERATION` | 502 | 内容审核拒绝 |
| `PROVIDER_TIMEOUT` | 504 | 上游超时 |
| `PROVIDER_ERROR` | 502 | 其他上游错误 |
| `ASSET_DOWNLOAD_FAILED` | 500 | 视频下载失败 |
| `ASSET_EXPIRED` | 410 | 上游链接已过期 |
| `UNEXPECTED_RESPONSE` | 502 | 代码生成平台返回的不是预期格式（如网关网页） |
| `TIMEOUT` / `NETWORK` | — | 代码生成调用超时或网络错误，记在 `text_jobs.error_code`，自动重试 |
| `UPSTREAM_TIMEOUT` | — | 代码生成调用跑到中转的时长上限（约 15 分钟）才被断开；不重试，按 0 分计入 |
| `SUITE_CHANGED` | — | 建批次后题库被修改，未执行的任务失败 |
| `INTERNAL` | 500 | 未预期错误 |

上游错误统一映射到上表，原始报文放 `jobs.raw_response_json`，详情页可展开。
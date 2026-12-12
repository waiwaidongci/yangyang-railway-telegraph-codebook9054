# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

## 号册抽签查错印

抽签筒子系统的完整规则、最优性证明与标准例数值见 [抽签查错印](LOTTERY.md)。
新增动作（均经同一个 `POST /v1/actions/{action}` 分发，也有同名 CLI 子命令）：

| 动作 | 输入要点 | 结果要点 |
| --- | --- | --- |
| `configure-lottery-cylinder` | `entries`（4/6 条，或 `generation` 引用已发布版本）与 `groups`（1–6 组 id） | `cylinder_id`、12 张签、每签半数条目、每条恰现 6 次；`objectives` 回传稽核最优 `auditor.best`、编审最优 `editor.best_mean`、本筒落点与 Pareto 前沿 |
| `draw-lottery-tag` | `cylinder` 与公证员报来的 `tag_number`（1–12）；省略则服务均匀代抽 | `draw.tag` 含该签条目及其批次/修订原件；重复开筒 409 |
| `submit-lottery-verification` | `cylinder` 与覆盖该签全部条目的 `verifications`（或 `misprinted_ids`） | `found_count` 与 `report_count=2*found_count`；错印原件按 `(entity,edition,revision)` 登记隔离 |
| `read-lottery-cylinder` | `cylinder` | 原版次来源、十二签、抽中原件、当时验印与报数 |
| `list-lottery-cylinders` / `list-misprint-originals` | 可选 `round`、`limit` | 筒清单 / 已隔离错印原件清单 |

别名：`configure-codebook-cylinder`、`configure-tag-cylinder`、`build-lottery-cylinder`、
`prepare-codebook-cylinder`、`open-lottery-cylinder`、`open-codebook-cylinder`、
`draw-codebook-tag`、`draw-cylinder-tag`、`record-lottery-verification`、
`record-codebook-verification`、`submit-codebook-verification`、`verify-lottery-tag`、
`read-codebook-cylinder`、`read-tag-cylinder`、`get-lottery-cylinder`、`cylinder-detail`。

验印判定的错印原件不再进入日常查号与旧版恢复的读模型；既有 `reading_trace`
查号单保存捕获时的完整结果，仍可经 `read-reading-trace` 看到当日引用的原件。


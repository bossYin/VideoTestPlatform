# 视频生成测试平台（VTP）

给投放部使用的三方视频生成中转评测平台：一次填写，矩阵化分发到多家中转，自动落盘、并排对比、给出硬指标证据，最后沉淀成平台榜单。

## 文档索引

| 编号 | 文档 | 内容 |
|---|---|---|
| 01 | [需求与范围](docs/01-需求与范围.md) | 问题、角色、用例、v1 边界、成功判据 |
| 02 | [架构设计](docs/02-架构设计.md) | 组件、技术栈、ADR、时序、并发、目录 |
| 03 | [数据库设计](docs/03-数据库设计.md) | 完整 DDL、索引、迁移策略 |
| 04 | [API 契约](docs/04-API契约.md) | 全部接口、请求响应样例、错误码 |
| 05 | [适配器规范与百度接入](docs/05-适配器规范与百度接入.md) | ProviderAdapter 接口、百度待填字段、新平台 SOP |
| 06 | [检测引擎](docs/06-检测引擎.md) | 检测项、算法、阈值、输出格式、验收 |
| 07 | [前端交互规格](docs/07-前端交互规格.md) | 页面、组件、交互、SSE、播放器同步 |
| 08 | [部署与运维](docs/08-部署与运维.md) | 本地启动、服务器部署、备份、清理 |
| 09 | [排期与验收](docs/09-排期与验收.md) | 逐日排期、验收清单、风险 |

## 技术栈

- 前端：Next.js 15 + React 19 + TypeScript + Tailwind + shadcn/ui
- 后端：Python 3.13 + FastAPI + SQLAlchemy 2 + Alembic
- 数据库：SQLite（WAL），预留 PostgreSQL
- 队列：数据库队列（v1 不引入 Redis）
- 媒体：ffmpeg / ffprobe 9.0.1（已安装）
- 检测：OpenCV + NumPy + Pillow，OCR 可选 RapidOCR

## 仓库结构（目标）

```
VideoTestPlatform/
├─ api/              FastAPI 服务 + worker
├─ web/              Next.js 前端
├─ data/             视频、封面、probe.json
├─ docs/             本文档集
├─ app.db            SQLite
├─ .env
└─ dev.ps1           一键启动
```

## 当前状态

- 架构与接口已定稿（本文档集）
- 百度 VOD 适配器已实测跑通：提交、轮询、下载、ffprobe（2026-12-14）
- 冒烟脚本 scripts/baidu_smoke.py 可直接复跑
- 下一步：FastAPI 骨架（D1–D3），先做登录、平台管理、批次展开
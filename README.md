# 模型测试平台（VTP）· Python 版

> **版本说明**：本仓库是平台的 **Python 版**，已经定版，功能不再变化，供参考。公司内部实际使用的是 **Go 版**，嵌套在公司内部平台里，不在这里展示；两版相互独立，本仓库的文档只描述 Python 版。

评测三方中转站的大模型服务质量，包含两个并列的模块：

- **视频生成测评**：一次填写，按「平台 × 模型 × 条数」批量提交，自动落盘、实时进度、并排对比，并对结果做规格与水印取证，沉淀成可比较的历史数据。
- **代码生成模型测评**（设计见 [11 代码生成模型测评设计](docs/11-代码生成模型测评设计.md)）：用同一套自写的代码题、工具调用、长上下文题，给各家中转里的各个模型打能力分，加上速度和成本，形成长期榜单，方便程序员挑模型；同时以原厂为基准，用指纹等探针校验中转是否换模型、注入提示词、截断上下文或降智。

## 视频生成测评：已实现功能

- 账号体系：登录、角色（admin / member）、管理员建号、首登强制改密、失败锁定
- 平台管理：设置页里自助添加中转（方舟兼容通用协议 / OpenAI 视频格式 / 百度 VOD），配置地址、接口路径、鉴权头、API Key、并发、超时，一键测试连通
- 参考素材：上传或粘贴参考图 / 首尾帧 / 参考视频；不支持的平台（如百度）自动取消勾选并提示
- 提示词库：每条可带参考素材和默认规格；勾选几条一起测，每条各用自己的素材；测完的结果也能存入
- 模型管理：别名、上游模型名、标准模型名（跨平台对齐）、单价、比例/时长/分辨率能力
- 批量任务：参数校验、去重、成本与耗时预估
- 调度：数据库队列、平台级并发、轮询退避、崩溃恢复、失败重试
- 落盘：流式下载、SHA256、ffprobe 元数据、封面抽帧、Range 播放
- 任务墙：SSE 实时进度、阶段耗时、失败原因
- 对比视图：2 到 4 路同步播放、逐帧、0.25x 慢放、2 倍放大、元数据表
- 检测：时长、分辨率、码率基线、文件复用、画面复用、循环拼接、水印模板、响应字段、计费核对（token 与实际交付像素对账）、规格一致性、耗时异常
- 公平调度：某平台占满并发时跳过它去领其他平台的任务；检测与 ffprobe 不阻塞轮询
- 批次取消、单条重试
- 人工评分：画面质量 / 动作自然 / 主体一致 / 可用性
- 历史批次：按批次查看任务墙与对比

## 代码生成模型测评：已实现功能

- 平台：OpenAI Chat、OpenAI Responses、Anthropic Messages 三种协议，设置页自助添加，新中转不用改代码；连通测试列出上游模型
- 模型：上下文长度、是否支持工具和思考、思考强度和思考预算、输入输出单价；可标记为 A（官方）/ B（可信云）级参照
- 题库：目录形式、内容哈希做版本；档位有完整、快速、绘图，也可以挑题测；私有题库放 `DATA_DIR/suites`，不入库
- 代码题：模型写代码，在沙箱里跑隐藏测试判分；按题型、难度汇总得分；默认题库带 10 道示例题和参考答案
- 竞赛题：单独一个类别，完整跑通原题测试才得分
- 沙箱：`python -I` 子进程 + 审计钩子，禁止联网、写文件、读外部文件、启动子进程，超时终止
- 出题校准：内置校准档位，按区分度给出每道题的保留或删除建议；`python -m app.textbench.calibrate check <题库>` 自检参考答案和工具题
- 工具调用：检查选对工具、参数符合定义和预期、多轮回填结果后的最终回答、不该调用时不调用；默认题库带 10 道示例题
- 长上下文：大海捞针（到模型上限），可以一道题同时考开头、中间、结尾和一条中途改过的信息，给出有效上下文长度；按上游报告的输入 token 检测中转是否截断输入
- SVG 绘图（鹈鹕测试）：鹈鹕骑自行车原题加两道自出题，报告页把各通道画的图并排展示，直观看出模型差距；回答里的 SVG 经过校验和清洗，不计入能力分
- 能力分：各类别得分带 95% 置信区间（按题重抽样）；通道之间逐题配对比较，判断差距是否显著，并分梯队；批次结束时成绩写入 `text_scores`
- 榜单：顶部是各模型原厂的成绩和它画的 SVG；中间是同一题库版本下每个通道最近一次成绩，默认按综合分（代码 60%、工具调用 20%、竞赛题 20%，长上下文单列）排名，也可按单类能力、速度、成本排序，按梯队分隔，按模型和中转筛选，查看历史成绩；新接入的通道只跑它自己就能上榜
- 历史趋势和模型对比：跨题库版本看完整档成绩的变化，改题处画竖线、前后不连线
- 真伪校验：和原厂基准（本批次的参照或库里最新的）比较，给出「模型被替换 / 上下文被截断 / 降智 / 可疑 / 无法判定 / 和原厂一致」并列出证据；没有基准时和同模型其他通道交叉对比
- 指纹探针：分词指纹（识别换模型和注入提示词）、思考过程是否被去掉、是否返回缓存、模型名是否被改写
- 性能与计费：首字延迟 P50 / P90、输出速度、错误分布、费用、输出用量倍率
- 调度：与视频共用 worker 和平台并发上限，限流和 5xx 自动重试；上游跑满时长上限才断开的按 0 分计入并单独标出
- 页面：榜单、模型测评列表、新建测评（自由勾选通道、挑题测、按模型和中转筛选、近期测过的提示、调用次数预估）、报告（真伪校验、综合得分、代码题得分、工具调用得分、长上下文、SVG 画廊、逐题通过率、校准结果、指纹对比、性能、分词明细）

## 技术栈

| 层 | 选型 |
|---|---|
| 前端 | Next.js 15.5 + React 19 + TypeScript，纯 CSS |
| 后端 | Python 3.13 + FastAPI + SQLAlchemy 2（async） |
| 数据库 | SQLite（WAL） |
| 队列 | 数据库队列，单 worker，不依赖 Redis |
| 媒体 | ffmpeg / ffprobe |
| 检测 | OpenCV + NumPy |
| 鉴权 | argon2id + JWT（HttpOnly Cookie） |

## 快速开始

前置：Python 3.13、Node 22、ffmpeg / ffprobe 在 PATH。

### 1. 后端依赖

    python -m pip install --target .deps -r api\requirements.txt
    $env:PYTHONPATH = "$PWD\.deps;$PWD\api"

本机 Python 安装未包含 venv 模块，所以依赖装在 .deps。标准环境也可以用 python -m venv .venv。

### 2. 启动 API

    .\run-api.ps1

默认 http://127.0.0.1:8000 ，首次启动自动建表并创建 admin，密码打印在控制台；也可以在 .env 里设置 ADMIN_INIT_PASSWORD。

### 3. 启动 worker

    $env:PYTHONPATH = "$PWD\.deps;$PWD\api"
    python -m app.worker

### 4. 启动前端

    cd web
    npm install
    npm run dev

打开 http://localhost:3000 。

## 开发与测试

开发依赖（pytest、ruff）装法同上：

    python -m pip install --target .deps -r api\requirements-dev.txt

后端检查（在 api 目录下）：

    $env:PYTHONPATH = "$PWD\..\.deps"
    python -m ruff check .            # lint
    python -m ruff format .           # 格式化
    python -m pytest --cov            # 测试 + 覆盖率

测试不依赖真实中转：tests/fakes.py 里的模拟中转站（httpx.MockTransport）扮演方舟兼容与 OpenAI 视频两种协议，调度器端到端测试会用 ffmpeg 现生成一段测试视频，本机没有 ffmpeg 时这部分自动跳过。

前端检查（在 web 目录下）：

    npm run lint
    npm run typecheck
    npm run build

提交前检查（可选，和 CI 一致）：

    pip install pre-commit
    pre-commit install

CI（.github/workflows/ci.yml）在每次推送 main 和每个 PR 上跑三项：后端 ruff + pytest（覆盖率不得低于 55%）、前端 eslint + tsc + build、gitleaks 扫描完整 git 历史。

### 协作约定

- main 只通过 PR 合并，CI 全绿才能合。
- 提交信息用 Conventional Commits：`feat:` `fix:` `test:` `style:` `chore:` `docs:`。
- 平台地址、单价、API Key 等公司信息只通过设置页存进数据库，不写进代码、文档和测试。

## 配置

复制 .env.example 为 .env：

| 键 | 说明 |
|---|---|
| APP_SECRET | JWT 与密钥加密的主密钥，生产必须替换 |
| DATABASE_URL | 数据库地址，默认 SQLite |
| DATA_DIR | 视频与封面目录 |
| ADMIN_INIT_PASSWORD | 首次启动的 admin 密码，留空则随机 |
| BAIDU_VOD_BASE_URL / BAIDU_VOD_TOKEN | 百度 VOD 接入信息 |
| PUBLIC_BASE_URL | 本平台公网地址；上传的参考视频要靠它让上游下载，留空则只能粘贴视频链接 |
| REF_IMAGE_MAX_MB / REF_VIDEO_MAX_MB | 参考图 / 参考视频大小上限，默认 10 / 50 |

前端代理的后端地址默认 http://127.0.0.1:8000 ，可用环境变量 API_ORIGIN 覆盖。

## 新增一家中转

1. 管理员登录 → 设置 → 中转平台 → 添加中转平台。
2. 接口格式与火山方舟 v3 一致的选「方舟兼容（通用）」，填地址、任务接口路径、API Key；鉴权头不是 `Authorization: Bearer` 的在「高级」里改。
3. 勾选该平台是否支持参考图 / 参考视频，可写一句给使用者的提示。
4. 到「模型」页添加模型，「标准模型名」和其他平台的同一模型填一样（如 seedance-2.0-fast）。
5. 回到平台列表点「测试连通」，不产生费用。

平台密钥在数据库中用 Fernet 加密，接口只返回尾号。

## 目录

    api/app/
    ├─ adapters/     视频平台协议适配（方舟兼容通用 / OpenAI 视频格式 / 百度 VOD）
    ├─ core/         配置、数据库、鉴权、加密
    ├─ inspector/    检测流水线与水印模板目录
    ├─ models/       ORM 表结构
    ├─ routers/      auth / users / providers / prompts / batches / jobs / assets / events / text
    ├─ services/     批次展开、调度、下载、媒体处理
    ├─ textbench/    代码生成测评：题库、探针、沙箱、能力分、榜单
    └─ worker.py     队列消费入口

    web/
    ├─ app/          leaderboard / text / workbench / runs / compare / settings / manual / login
    ├─ components/   侧栏导航、设置页面板、提示词库、SVG 画廊
    └─ lib/          API 客户端与类型

    docs/            设计、接口、开发步骤、CHANGELOG
    scripts/         百度接口冒烟测试

## 文档

- [需求与范围](docs/01-需求与范围.md)
- [架构设计](docs/02-架构设计.md)
- [数据库设计](docs/03-数据库设计.md)
- [API 契约](docs/04-API契约.md)
- [适配器规范与百度接入](docs/05-适配器规范与百度接入.md)
- [检测引擎](docs/06-检测引擎.md)
- [前端交互规格](docs/07-前端交互规格.md)
- [部署与运维](docs/08-部署与运维.md)
- [版本范围与验收](docs/09-版本范围与验收.md)
- [开发步骤](docs/10-开发步骤.md)
- [代码生成模型测评设计](docs/11-代码生成模型测评设计.md)
- [校准与出榜操作手册](docs/12-校准与出榜操作手册.md)
- [开发日志](docs/CHANGELOG.md)

## 版本状态

Python 版已定版（2026-12-25），包含上面列出的全部功能；不包含的内容见 [09 版本范围与验收](docs/09-版本范围与验收.md)。后端测试、ruff、ESLint、GitHub Actions CI、gitleaks 均已接入。

## 注意

- app.db、data/、.env、.deps/、web/node_modules、.claude/ 均不入库。
- 上游视频 URL 通常 24 小时过期，平台在任务成功时立即下载落盘。
- Seedance 生成耗时波动较大，实测 2.5 到 20 分钟，取决于上游排队。
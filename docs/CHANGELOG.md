# 开发日志（CHANGELOG）

> 规则：每次改代码前先读本文件；每次改完追加一条。倒序排列，最新在最上面。

---

## 2026-12-18 · 修复：榜单画廊遇到没填标准模型的通道时 500

- 现象：榜单页顶部报 Internal Server Error。原因是 `/api/text/leaderboard/drawings` 给通道排序时直接用了标准模型字段，有通道没填（为 None）时和字符串比较抛 TypeError。
- 修复：画廊改用 `canonical_of()` 取标准模型，没填时按上游模型名归组，和批次页、新建测评页规则一致；原厂通道的匹配也按同一规则。
- 新增回归测试，覆盖没填标准模型的通道画过图的情况。

---

## 2026-12-18 · 管理员可删除平台、模型和榜单记录

- 设置里平台、模型每行新增红色「删除」：彻底删除平台（连同模型）或模型，以及全部记录（视频任务和生成的文件、文本任务、SVG 评分、榜单成绩），删空的批次一起删，不能恢复。有任务在运行时拒绝（409），先取消批次。原来的「停用」保留，改走 PATCH。
- 接口变化：`DELETE /api/providers/{id}`、`DELETE /api/models/{id}` 由「停用」改为「彻底删除」，返回删除数量。
- 榜单每行、SVG 画廊每个通道新增「删除」（只有管理员看得到）：`DELETE /api/text/leaderboard/scores` 删掉这个通道在这张榜的全部成绩（报告保留，旧报告不会再把成绩写回）；`DELETE /api/text/leaderboard/drawings` 删掉它在该题库画过的全部图和评分。
- 新增 `services/purge.py` 和测试 `test_admin_delete.py`；文档 04、07 同步。

---

## 2026-12-18 · 报告改为综合得分表；思考模型画图上限放宽到 65536

- 报告里的「能力对比」（名次、梯队、两两比较）改为「综合得分」表：每个通道一行，列出综合分、各类得分和与原厂的综合差距。只测一个通道时就一行，不再出现容易误解的「第 1 名 / 第 1 梯队」；多个通道的排名看榜单。报告接口每个通道新增 `composite`、`vs_reference_composite`，顶层新增 `weights`。
- 章鱼弹钢琴的图多个通道被截断：思考模型先想 2 到 3 万 token，32768 的上限被思考用光（有的通道正文一个字都没写）；没勾「支持思考」但实际会思考的模型只有 8192。勾了「支持思考」的模型画图上限放宽到 65536；普通模型保持 8192（不少接口输出上限只有 8k）。
- 文档 07、11 同步。

---

## 2026-12-18 · 榜单最前面一列改为排名

- 去掉榜单每行前面的勾选框和「两两比较」卡片，换成排名：按当前排序方式排第几，前三名显示金、银、铜奖杯，没有这一列成绩的通道显示「—」。
- 和原厂的差距仍看「与原厂」列；比较接口 `GET /api/text/leaderboard/compare` 保留，前端暂不使用。
- 文档 07、11 同步。

---

## 2026-12-18 · 侧栏：代码生成的新建测评和历史记录分开

- 侧栏「代码生成」改为三项：榜单、新建测评（`/text/new`）、历史记录（`/text`，测评列表和报告）。原来的「模型测评」一栏拆开，和视频生成的「新建测试 / 历史批次」对应。
- 列表页标题改为「代码生成测评记录」，报告页面包屑改为「历史记录 / 报告」。文档 07 同步。

---

## 2026-12-18 · 榜单默认看正式题库，综合分改为 60 / 30 / 10

- 榜单页原来固定打开内置示例题库 `default`，正式题库的成绩要手动切换才能看到。现在题库列表加载完后，有私有题库时默认打开它，加载失败时才退回 `default`。
- 综合分权重改为代码 60%、工具调用 30%、长上下文 10%（原为 50 / 25 / 25）；题库缺某类时仍在剩下的类别里归一。综合分只在查榜时算，历史成绩自动按新权重显示。
- 文档 04、11、12 同步。

---

## 2026-12-18 · 校准档只跑完整档的代码题

- 完整档的代码题写了 `tags` 时，内置「校准」档位只跑这些题（正式题库即 5 道大任务 + 5 道推理题），快速档的旧题不再重复跑；没有按标签分档的题库仍跑全部代码题。
- 文档 04、11、12 同步。

---

## 2026-12-18 · 代码题按通过比例给分，完整档改为大任务和推理题

- 校准发现强模型在 37 道单函数题上全部满分，拉不开差距。
- 代码题新增 `scoring: partial`：得分 = 通过的测试数 ÷ 测试总数；整体超时或崩溃时逐条重跑，避免一个死循环让整题记 0 分。
- 新增两种题型：`project`（大任务，一份完整规格、几十条测试）和 `reasoning`（推理题，写 `answer()` 返回答案，按答对的部分给分）。
- 档位支持按标签选题：类别里写 `tags: [...]`，只从带这些标签的题里选。
- 代码题的沙箱运行统一走 `in_slot`，逐条重跑时也受并发上限约束。
- 内置示例题库加了 1 道大任务、1 道推理题（共 12 道代码题）。
- 私有正式题库（不入库）：完整档代码题改为 5 道大任务 + 5 道推理题，快速档取原 37 题里的 10 道；都通过了参考答案自检，空实现得 0 分。
- 文档 11（给分方式、题型、标签选题、档位表）、12（大任务和推理题的出题方法）同步更新。

---

## 2026-12-18 · 每道题只调用 1 次

- 内置「校准」档位改为每题 1 次，结果只有对或错；手册和设计文档里的快速档、完整档也按每题 1 次重算了次数和耗时。
- 同样的预算优先多出题，置信区间主要看题数。
- 手册补充：每题 1 次时至少要两个强弱不同的通道跑完，校准建议才有意义。
- 内置示例题库 `default` 的档位不变（只用于测试和演示）。

---

## 2026-12-18 · 校准档改为每题 3 次

- 内置「校准」档位从每题 5 次改为 3 次，44 道代码题时每个通道 132 次调用，耗时少约四成。
- 判定阈值不变：3 次全对才算「太简单」，全错才算「太难」，通道之间差一次（33 个百分点）即可算「保留」。
- 同步前端提示和文档 04、07、11、12。

---

## 2026-12-18 · T8 准备：校准与出榜操作手册

- 新增 docs/12-校准与出榜操作手册.md：私有题库的目录和写法、参考答案自检、选通道跑校准、按建议删题定档、原厂先跑再跑中转、绘图打分。
- 02 补上代码生成的组件目录（stats / scores / verdict / leaderboard / reviews / calibrate / executor、榜单页、SVG 组件）。
- 03 补上 `text_scores`、`text_reviews` 的建表语句，去掉「规划中」说明。
- 私有候选题库已写好并通过自检（不入库）。

---

## 2026-12-17 · T7b SVG 人工评分

- 新表 `text_reviews`：每人对每张图一个 1 到 5 分，再打覆盖，可撤销。
- 接口 `PUT /api/text/jobs/{job_id}/review`；报告的 `svg_gallery` 和榜单画廊的每张图带 `job_id`、平均分、评分人数、我的分；榜单画廊的通道带评分和 `by_rating` 顺序。
- 通道分是各张图平均分的平均，每张图权重相同。
- 页面：图下 5 颗星打分；榜单最下方新增「SVG 绘图测试」，图比上方小一些（每张最宽 300px），按评分从高到低排，没评过的在最后；报告页画廊也能打分。
- 只给人看，不计入能力分，也不参与真伪判定。
- 榜单布局：顶部只留题库、版本、档位；按模型、按中转和排序挪到大榜单卡片里；原厂基准区只看图，不打分。

---

## 2026-12-17 · SVG 画布统一 4:3

- 系统提示要求画布固定 `viewBox="0 0 800 600"`、铺满不留白边、不写 width / height，画廊里几张图大小一致。

---

## 2026-12-17 · SVG 题改成动画

- 三道 SVG 题都要求画成循环播放的动画；鹈鹕原题保留英文主句，后面加一句动画要求。
- 系统提示说明动画用 SVG 动画元素或 CSS，不用 JavaScript（脚本本来就会被清洗删掉）。
- 判分记录 `animated`（图里有没有动画），画廊在题目旁标「动画 / 静态」。
- 改题目后题库版本随之变化，之前画的静态图仍留在旧版本下。

---

## 2026-12-17 · 画廊排版

- 图框按 SVG 自己的宽高比（读 viewBox），4:3 的图不再上下留白；一行三张用同一个比例，题目对齐。
- 三张图之间的间距加大到 24px，通道之间 28px。
- SVG 动画（`<animate>`、CSS 动画）本来就能显示；目前的题没要求动画，模型画的都是静态图。

---

## 2026-12-17 · 思考模型的输出上限

**状态**：完成（后端用例全部通过；前端 lint / tsc 通过）

- 起因：自测时一个会思考的原厂模型画图题 6 次全部失败，每次 8192 个输出 token 全是思考，正文为空。这个模型会思考，但设置里没勾「支持思考」。
- 勾了「支持思考」的模型，代码、画图、工具调用题的输出上限放宽到 32768；长上下文放宽到 8192，且输入加输出不超过窗口。
- 画图题新增错误「思考用完了输出上限，没来得及画」。
- 报告顶部提示返回了思考但没勾「支持思考」的模型，以及被上限截断的次数。

---

## 2026-12-17 · SVG 每题一张、画廊三图并排

**状态**：完成（后端用例通过；前端 lint / tsc 通过；用模拟中转在浏览器里看过报告页和榜单顶部）

- SVG 题每题只画一张（完整档和绘图档）；绘图档 5 个通道只要 15 次调用。题库配置变了，默认题库版本随之更新。
- 报告页画廊改为每个通道一行、三道题的图并排；榜单顶部原厂基准的三张图同样并排，不再用 chip 切换。
- 本机自测时发现批次一直 0%：worker 没有启动。worker 需要和 API 一起运行（见 README「启动 worker」）。

---

## 2026-12-17 · T7a 榜单改版

**状态**：完成（后端用例全部通过；前端 lint / tsc 通过；用 5 个模拟中转跑原厂基准、各中转和一次绘图档，在浏览器里验证过）

- 侧栏把代码生成放在视频上面；首页、登录后默认进榜单，侧栏主按钮改为「新建测评」。
- 综合分：代码 50%、工具调用 25%、长上下文 25%，带 95% 区间和梯队，能做配对比较；榜单默认按综合分排名，新增综合列，「与原厂」改为比较综合分。
- 榜单顶部新增「原厂基准」：每个标准模型一排，原厂的综合分、各类得分和它画的 SVG，可切换题目、点图放大。
- 新接口 `GET /api/text/leaderboard/drawings`：每个通道最近一次画的 SVG，并标出原厂通道。
- 新建测评新增内置「绘图」档位：只画 3 道 SVG 题，每题 2 次；不算能力分、不写榜单成绩、没有真伪结论。
- SVG 显示抽成公共组件，报告页和榜单页共用。

---

## 2026-12-17 · T6 榜单与真伪校验

**状态**：完成（后端 310 个用例通过；前端 lint / tsc 通过；用 5 个模拟中转先跑原厂基准、再只跑各中转，在浏览器里验证过榜单、新建页和报告页）

- 真伪判定：按「换模型 → 截断 → 降智 → 可疑 → 无法判定 → 一致」的顺序判断，单类显著偏低要求区间整体低于 0 且差超过 15 分；每条结论附证据。没有原厂基准时和同模型其他通道交叉对比（D 级，结论最多到「可疑」）。
- 基准：建批次不再自动带参照，比较用本批次的参照或库里最新的原厂基准；成绩里存下指纹观测，以后不用重跑参照就能比对分词指纹。结论在批次结束时写入 `text_scores`，之后不变。
- 榜单接口和页面：每个通道最近一次成绩，排序、梯队分隔、筛选、旧榜切换、两两比较、历史成绩、过时标灰。侧栏新增「榜单」。
- 新建测评：自由勾选，按模型、按中转筛选，全选和清空；参照通道单独勾选即跑原厂基准；近 30 天测过的通道提示不必重跑。
- 报告页：新增真伪校验卡片。
- 预览中发现原厂自己的开放题回答也完全一样时，中转被误判为「返回缓存」，已修正。
- 验收：正常、换模型、截断、降智四种模拟中转的结论全部判对；新通道只跑自己就出现在榜单上。

---

## 2026-12-17 · SVG 绘图（鹈鹕测试）

**状态**：完成（提前做了 T7 里的 SVG 题和画廊；后端 296 个用例通过；前端 lint / tsc 通过；用 4 个模拟中转跑完整档，在浏览器里验证过画廊）

- SVG 探针：取出回答里的 `<svg>`，补命名空间，校验 XML，删掉脚本、事件属性和外部链接；截断、没有 SVG、语法错误分别记录。
- 默认题库：鹈鹕骑自行车原题（英文原样保留）和两道自出题（水豚骑电动滑板车、章鱼弹钢琴）；快速档画鹈鹕 1 次，完整档各画 2 次。
- 报告：新增 `svg_gallery`，按题分组、参照在前；报告页新增 SVG 画廊，按题切换、点图放大。只给人看，不计入能力分。
- 人工评分和题目对比页留在 T7。

---

## 2026-12-17 · T5 能力分、配对比较和榜单成绩

**状态**：完成（后端 288 个用例通过；前端 lint / tsc 通过；用 4 个模拟中转跑完整档，在浏览器里验证过能力对比卡片）

- 统计：按题重抽样的 95% 置信区间；两个通道逐题配对比较，区间不含 0 才算显著；按与领头通道是否显著不同分梯队。种子固定、先排序再重抽样，结论稳定。
- `text_scores` 表：批次结束时 worker 写入每个通道的类别分、区间、分项、每道题通过率和性能、费用，供 T6 榜单使用。
- 报告：各类别汇总带区间；批次结束后给出排名、梯队、两两比较和每个通道与原厂的差距。
- 报告页：新增「能力对比」卡片，可切换类别、任选两个通道比较。
- 预览验证：原厂和「一样强」的通道同在第一梯队、无差异；最弱的通道在三类上都显著低于原厂；中等通道在 10 道题上差 30 分不显著，说明示例题库不足以进榜单。

---

## 2026-12-17 · T4 工具调用和长上下文

**状态**：完成（后端 276 个用例通过；前端 lint / tsc 通过；用强 / 中 / 弱三个模拟中转在浏览器里验证过快速档和完整档报告）

- 工具调用探针：六种题型（单个工具、选对工具、复杂参数、并行调用、多轮、不该调用），检查调用格式、工具名、参数定义、参数值和最终回答；多轮题把工具结果回填后继续对话，最多 4 轮。默认题库 10 道示例题，自检命令覆盖工具题。
- 长上下文探针：按题目 ID 确定性生成草堆，8k 到模型上限 × 三个位置；库里只存占位符，发送前展开。给出有效上下文长度；按上游报告的输入 token 检测截断，不依赖参照。
- runner：支持一道题多次调用（用量、耗时累加）和发送前生成请求；题目格式检查改为按类别登记。
- 报告页：工具调用得分表、长上下文表（各长度各位置找到率、有效长度、截断结论）。
- 预览验证时，会截断输入的模拟中转在 32k 档被判为「输入被截断」（应约 32.4k，上游只报 15.0k）。

---

## 2026-12-17 · T3 代码题、沙箱与出题校准

**状态**：完成（后端 232 个用例通过；前端 lint / tsc 通过；用模拟中转在浏览器里验证过报告页和校准页）

- 沙箱：`python -I` 子进程跑模型代码，审计钩子禁止联网、写文件、读外部文件、启动子进程、加载 C 库，超时直接结束；Linux 上再限制内存和 CPU。20 个安全用例覆盖正常、断言失败、死循环、打印刷屏、联网、读写文件、子进程、环境变量。
- 代码题探针：提取最后一个 Python 代码块（兼容未闭合和无代码块的情况），在沙箱里跑隐藏测试，全部通过才算做对；判分记录里保存代码、失败用例和原因。
- 默认题库：10 道示例代码题，覆盖规格、修 bug、改代码、算法、标准库五种题型和三档难度，每道带参考答案；单元测试检查参考答案能通过、空实现不能通过。
- 出题校准：内置「校准」档位（全部代码题、每题 5 次、不带参照），报告按区分度给出建议；`python -m app.textbench.calibrate check` 自检参考答案。
- 报告页：代码题得分（分题型、难度）、逐题通过率矩阵、校准结果表；新建页支持校准档位。
- 顺带修正：快速档按题型轮流抽题；费用预估每次最多按 2000 个输出 token 计（原来按 max_tokens 的一半，代码题会高估十几倍）。

---

## 2026-12-17 · 代码生成测评改为能力对比与榜单为主

**状态**：完成（仅文档）

- 方向：和使用方确认后，代码生成测评的首要目标改为**对比各家中转里各个模型的能力**，让程序员挑好用的；和原厂比较、判断降智或换模型保留为榜单上的“真伪校验”一列。
- 设计文档 11：目标与核心思路重写；参照改为“原厂基准”，原厂先跑出基准再跑各中转；代码题补充题型、出题原则和按区分度校准的流程；判定改为能力分（按题重抽样的置信区间）、配对比较、梯队和长期榜单；`baselines`、`text_verdicts` 合并为 `text_scores`；前端增加榜单页，新建页改为自由勾选；T3 到 T8 重新拆分。
- 01 新增 UC-15 看榜单，02 新增 ADR-11 并标注 ADR-10 已被取代，03、04、07 加规划说明，09 更新排期和验收清单，README 同步。

---

## 2026-12-16 · “文本”改称“代码生成”，旧文档补齐

**状态**：完成（后端 157 个用例通过；前端 lint / tsc 通过）

- 叫法：这些模型主要用来写代码，“文本”只是为了和视频区分，不够直观。界面和文档统一改称“代码生成”：侧栏分组“视频生成 / 代码生成”，页面“代码生成模型测评”，平台类型“代码生成平台”。代码、接口路径（/api/text/*）和数据库（modality = 'text'、text_jobs）不改，已有数据不受影响。
- 设计文档 11 改名为《代码生成模型测评设计》，各文档里的链接同步更新。
- 01 到 10 补上代码生成部分：需求与用例（01）、组件 / ADR / 时序 / 目录（02）、新字段与 text_jobs 表（03）、/api/text 接口与错误码（04）、页面规格（07）、私有题库备份（08）、T1 到 T8 排期与验收清单（09）。
- 03 的迁移方式按实际实现更正：没有用 Alembic，启动时按清单自动补列。
- README 补充代码生成已实现功能与当前进度。

**下一步**：T3 代码题与沙箱。

---

## 2026-12-16 · T2：文本任务调度、建批次、指纹探针、性能统计

**状态**：完成（后端 157 个用例全部通过；前端 lint / tsc 通过；在独立测试环境里用两个本地模拟中转走通：参照通道判为正常，注入 9 个 token 并返回缓存的通道判为可疑）

- 数据库：新增 text_jobs 表，一次模型调用一行；batches 增加 suite_id、suite_version、tier。老库自动补列和建表。
- 题库：目录形式，suite.yaml 定义档位，题目放在 <类别>.yaml 或 <类别>/*.yaml；版本号是内容哈希（统一换行）；私有题库放 DATA_DIR/suites，不入库。默认题库先放指纹题。
- 指纹探针：6 段固定输入比对 prompt_tokens（一致 / 固定差值即疑似注入 / 差值不固定即疑似换模型 / 无用量）；思考过程被去掉；开放题多次采样完全相同即疑似缓存；模型名不同只做提示。两边协议不同时注明固定差值可能来自协议开销。
- 性能：首字 P50/P90、输出速度、错误率与分布、费用；输出用量倍率与参照比较，高 30% 提示可能虚报。
- 调度：worker 轮流领取视频和文本任务，平台并发上限共用；限流、5xx、超时、网络错误自动重试 2 次；启动时恢复在途文本任务。
- 接口：/api/text/suites、/targets、/batches（建、列、报告、取消）。建批次时每个标准模型自动带上参照通道（A 优先于 B）。视频批次列表不再出现文本批次。
- 前端：侧栏分视频 / 文本 / 管理；新增文本测评列表、新建测评、报告页（指纹对比、性能与计费、分词明细），进行中每 3 秒轮询。平台更名为「模型测试平台」。
- 与设计的出入：进度用轮询而不是 SSE（11.9 已注明）。

**下一步**：T3 代码题与沙箱。

---

## 2026-12-16 · 补充 OpenAI Responses 协议

**状态**：完成（后端 113 个用例全部通过）

- 公司自有中转用 OpenAI Responses 格式（/v1/responses），新增 openai_responses 适配器，设置页接口类型里可直接选。
- 适配器基类接管发请求、计时和连通测试，各协议只实现请求体构造和响应解析。
- 公司自有中转里有 DeepSeek 原厂通道，可直接作为 A 级参照，不用另开官方账号；设计文档 11.3、11.4、11.14 同步更新。

**下一步**：在设置页接入公司中转，做一次真实连通测试；然后进入 T2。

---

## 2026-12-16 · T1：文本平台与模型、两个文本适配器

**状态**：完成（后端 102 个用例全部通过，覆盖率 63%；前端 lint / tsc 通过；设置页已在独立测试环境里手动走通）

- 数据库：provider_models 增加 modality、参照与等级、上下文长度、工具 / 思考能力、输入输出单价；batches 增加 modality。老库自动补列，已有数据默认 video。
- 新增 api/app/textbench/adapters：openai_chat 与 anthropic_messages 两个协议，统一请求与结果格式，一律流式，记录首字延迟、用量、思考内容和工具调用。
- 思考开关、是否流式、鉴权头都由平台配置决定，新中转不用改代码。
- 平台接口：协议表标注模态，平台列表可按模态筛选；视频与文本平台不能互相切换；文本平台的连通测试先查模型列表，不可用时发一条极小的对话。
- 视频侧：建视频批次拒绝文本平台，新建测试页只列视频平台。
- 设置页：分别添加视频平台和文本模型平台；文本模型表单支持单价、上下文、能力和参照等级。
- 测试：新增模拟文本中转站 tests/fakes_text.py（两种协议的流式与非流式响应），以及适配器与接口用例共 35 个。

**下一步**：T2（题库加载与探针执行框架）。

---

## 2026-12-16 · 文本模型测评设计稿

**状态**：设计评审中

- 新增 docs/11-文本模型测评设计.md：参照分级（官方 / 可信云 / 历史快照 / 交叉对比）、两套协议适配、六类探针、统计判定规则、数据结构、题库与档位、调度、前端、测试策略、T1 到 T8 开发拆分。
- README 改为「模型测评平台」，视频与文本两个模块并列；05 / 06 / 07 标注为视频专用。
- 视频 S10：榜单与 90 天清理延后，部署与文本模块一起打包。

**下一步**：设计评审通过后开始 T1（数据结构、文本适配器、设置页）。

---

## 2026-12-16 · 工程化：测试、Lint 与 CI

**状态**：完成（本地 67 个后端用例全部通过，覆盖率 58%；前端 lint / tsc / build 通过；gitleaks 扫描全历史无泄露）

- 修复 requirements.txt 漏换行，Pillow 与 cryptography 粘成一行导致无法安装。
- 后端引入 ruff（lint + 格式化），全量格式化单独成一次提交，已写入 .git-blame-ignore-revs。
- 新增后端测试与模拟中转站 tests/fakes.py：计价、加解密、适配器、鉴权与权限、Key 不明文回传、建批次校验、调度器端到端（成功 / 上游失败 / 可重试错误 / 不可重试错误 / 公平领取 / 崩溃恢复）。
- 前端接入 ESLint，新增 lint / typecheck 脚本。
- 新增 GitHub Actions CI 与 pre-commit 配置，main 走 PR 合并。

---

## 2026-12-16 · 任务墙与对比页显示本批提示词

**状态**：完成

- 批次详情接口返回本批提示词，任务墙在进度条下、参考素材上方新增「本批提示词」卡片；长提示词卡片内可滚动。
- 对比页在「选择视频」上方同样显示本批提示词。
- 去掉提示词卡片左侧的蓝色强调边，与参考素材卡片样式保持一致。
- 已在浏览器中核对任务墙与对比页。

---

## 2026-12-15 · 全站 UI 升级

**状态**：完成（桌面与 375px 手机宽度逐页截图复查）

- globals.css 重写：统一设计变量（颜色、圆角、阴影、焦点环），按钮不折行，标题区与卡片标题区（card-head）自动换行，不再出现按钮压住输入框。
- 工作台：平台 / 模型改为选项卡片；生成参数单独成卡，每项占整行。
- 任务墙：竖版视频完整显示（不再裁切或撑高卡片）；状态标签不折行；详情里码率 / 大小换成 Mbps / MB，检测项显示「通过 / 留意 / 异常 / 未检测」，未检测为灰点。
- 历史批次：表格新样式，批次名可点，加「导出」。
- 对比页、设置页、提示词抽屉：标题与按钮间距统一，表格可横向滚动；设置页标签栏去掉多余滚动条。
- 窄屏：≤900px 工作台右栏下移；≤640px 单列、导航隐藏品牌名和用户名。

---

## 2026-12-15 · Excel 导出、提示词库

**状态**：完成（接口已测，页面效果待登录后目测）

**改动文件**：api/app/routers/prompts.py（新增）、api/app/services/export.py（新增）、api/app/routers/batches.py、api/app/main.py、web/components/prompt-library.tsx（新增）、web/app/workbench/page.tsx、web/app/runs/[id]/page.tsx、web/app/compare/page.tsx、web/lib/api.ts、web/app/globals.css

- `GET /api/batches/{id}/export.xlsx`：两张表。「批次信息」含提示词、参考素材、状态分布；「任务明细」每条任务一行，含平台、模型、参数、状态与失败原因、生成耗时、计费方式、实际宽高 / 时长 / 帧率 / 码率 / 编码器 / 大小、检测结论与分数（按红黄绿着色）、异常项、需留意项、未检测项、四维评分均值、评分人与备注、时间、SHA256。不含金额。首两列冻结并带筛选。
- 任务墙和对比页加「导出 Excel」按钮。
- 提示词库 `GET/POST/PATCH/DELETE /api/prompts`：所有登录用户可新建和使用；只有创建人和管理员能改、删。支持按分类筛选和关键字搜索。
- 工作台提示词旁加「从提示词库选」「存入提示词库」，从侧边抽屉选用、新建、编辑、删除；替换已有输入前会确认。

**验证**：在数据库副本上测了新建、分类、搜索、空标题 422、非创建人改删 403、管理员改删、导出 200 与不存在批次 404；导出文件内容逐行核对。

---

## 2026-12-15 · 只显示计费方式、任务墙参考素材、对比页检测总结

**状态**：完成（页面效果待登录后目测）

- 去掉工作台、设置、对比页上的金额，只显示计费方式（按 token / 按秒 / 按条）；TeamoRouter Flex 设为按秒、Basic 设为按 token。
- 批次详情接口新增 refs（本批参考素材）和每条任务的 checks（检测明细）。
- 任务墙进度条下显示本批参考素材，编号与提示词里的 @图片N / @视频N 对应。
- 对比页新增「检测总结」：结论、一句话总结、异常项、已通过项；跳过或样本不足的检查单列为「未检测」，不算作通过。

---

## 2026-12-15 · 接入 TeamoRouter、按 token 预估成本

**状态**：完成（TeamoRouter 待管理员填 key 后真实出片验证）

**改动文件**

- api/app/adapters/openai_video.py（新增）、base.py、ark.py、registry.py
- api/app/services/pricing.py（新增）、batch_service.py、references.py、runner.py、downloader.py
- api/app/models/orm.py（provider_models.input_mode、jobs.idem_key）、core/db.py
- api/app/schemas/providers.py、routers/providers.py、routers/jobs.py、inspector/pipeline.py
- web/lib/api.ts、web/app/workbench/page.tsx、web/components/settings/models-panel.tsx

**做了什么**

- 新协议「OpenAI 视频格式（/v1/videos）」：文生 / 图生用 seconds + size，图生首帧用 input_reference；参考生用 duration + resolution + aspect_ratio + reference_image_urls / reference_video_urls。参考图和视频都以 data URL 内嵌，不需要公网地址。创建带 Idempotency-Key（jobs.idem_key，自动重试复用，手动重试换新）。成片从 /v1/videos/{id}/content 带鉴权下载，跨域跳转不转发鉴权头。连通测试查 /v1/models?type=video，不扣费。
- 模型新增「输入方式」：不限 / 文生 / 图生 / 参考生。提交时按模型校验素材，工作台在模型卡片上提示缺什么；选了参考生模型时提示用 @图片1、@视频1 编号。
- 写入 TeamoRouter 平台与指南中的 10 个模型（2.5 / 2.0 × Flex / Basic × 文生 / 图生 / 参考生），密钥为空、平台停用；没有密钥时不能启用。
- 检测：响应字段改为接受 usage 或 quote；规格一致性支持 size（宽x高）和 seconds。
- 成本预估新增「按 token 计价」：token ≈ 短边² × 16/9 × 24 × 时长 ÷ 1024，随时长和分辨率变化；百度模型改为 37.04 元 / 百万 token（与原 720p 5s ¥4 等价）。
- 错误码：402 → 余额不足，413 → 请求体过大。

**验证（真实回显）**

- 本机直连 https://api.teamorouter.ai/v1/models 未带 key 返回 401，无需代理。
- Mock 服务测试：三种模式请求体与指南一致，Idempotency-Key 透传；completed → succeeded，failed 读出 error.code；302 到其他域名下载时鉴权头未被转发；402 → PROVIDER_QUOTA。
- 模式校验 7 组用例全部符合预期。
- tsc 无报错；设置页显示 TeamoRouter「未配置 / 停用」。

**说明**

- 指南未提到 seed 字段，Teamo 请求不带种子，「各平台相同种子」对它不生效。
- 4k 档未接入；Teamo 价格以每单 quote（美元）为准，模型单价先填 0，需要管理员补。
- 标准模型名按 seedance-2.5-flex 等填写，与百度「2.0 Fast」是否同一模型未确认，没有对齐。

---

## 2026-12-14 · 平台配置化、参考素材、反掺水检测、调度修正

**状态**：完成

**改动文件**

- api/app/adapters/ark.py（新增，方舟兼容通用适配器）、baidu.py（改为其子类）、base.py、registry.py
- api/app/services/provider_config.py、services/references.py、routers/references.py（新增）
- api/app/models/orm.py（canonical_model、refs_json、generated_at、ref_files 表）、core/db.py（自动补列）
- api/app/schemas/providers.py、schemas/batches.py、routers/providers.py、routers/batches.py、routers/jobs.py
- api/app/services/runner.py、worker.py、batch_service.py、downloader.py、inspector/pipeline.py
- web/app/settings/page.tsx、web/components/settings/*（新增）
- web/app/workbench/page.tsx、runs/[id]/page.tsx、login/page.tsx、components/top-nav.tsx、lib/api.ts、globals.css、next.config.mjs
- .env.example、README.md

**做了什么**

- 平台配置化：新增「方舟兼容（通用）」协议，接口路径、鉴权头、密钥前缀、参考素材能力、提示语都可在设置页配置；新接一家方舟兼容中转不用写代码。新建平台默认超时 1000 秒。
- 设置页：中转平台（增改、测试连通、启停）、模型（含标准模型名、能力）、账号（建号、重置密码、改角色、停用）、我的密码。首次登录跳转改密。
- 参考素材：上传 jpg/png/webp/mp4/mov 或粘贴链接；图片可选参考图/首帧/尾帧，视频为参考视频。图片以 data URL 提交；上传的视频需配置 PUBLIC_BASE_URL，上游通过签名链接拉取。百度协议默认不支持，工作台自动取消勾选并提示。
- 反掺水检测：新增「计费核对」（上游 token 用量 vs 宽×高×帧率×时长÷1024）和「规格一致性」（上游声称的分辨率/帧率/时长 vs 实际文件、低帧率告警）。文件/画面复用在「同提示词同种子」时降为黄灯并提示可能同一上游。
- 修复：分辨率检测只比高度，竖屏 9:16 会被误判红灯，改为比短边。
- 修复：latency_ms 原来在检测完成后才写，导致耗时异常检测永远跳过；现在只算到上游报告完成（generated_at），不含下载和检测。P50 预估改用 latency_ms。
- 工作台：各平台使用同一随机种子（默认开），每轮重复种子 +1；模型卡片显示所属平台。
- 调度：某平台已占满并发时 worker 跳过它领取其他平台任务；ffprobe、封面抽帧、OpenCV 检测移到线程，不再卡住其他任务的轮询。
- 取消批次 POST /api/batches/{id}/cancel、重试任务 POST /api/jobs/{id}/retry，任务墙有对应按钮；轮询中被取消不会再被覆盖回 running。

**验证（真实回显）**

- 在数据库副本上跑 API（8010 端口）：创建方舟平台默认 timeout_s=1000；自定义路径与 X-Api-Key 头生效；百度路径固定。
- 百度 + 参考图 → 422「平台 百度VOD 不支持参考图」；上传视频未配公网地址 → 422；首帧与参考图混用 → 422；方舟平台 + 首帧图 → 201。
- 取消批次 → cancelled_jobs=1，批次 cancelled；重试 → pending。
- 真实 Seedance 视频重新检测：计费核对 108900 token / 实际约 109900，比值 0.99，通过；规格一致性通过；耗时异常检测恢复生效。
- claim_one 对已满平台返回 None，其他情况正常领取。
- npm run build 成功，9 个路由；浏览器里设置页、工作台参考素材与百度自动取消、任务墙重试按钮均正常。

**说明**

- 方舟参考素材的 role 字段（first_frame / last_frame / reference_image / reference_video）按方舟 Seedance 文档格式实现，具体中转是否支持需要用真实密钥各测一条。
- 计费核对的公式用现有 3 条 Seedance 2.0 Fast 720p 数据验证过，其他模型/分辨率如果系统性偏离，需要调整阈值。
- 现有百度平台的超时仍是 1800 秒，没有改动；1000 秒只是新建平台的默认值。
- app.db 里的测试数据（j_sse、j_s5test 等）尚未清理。

**下一步**：S10 榜单（按标准模型跨平台聚合）、Excel 导出、部署

---

## 2026-12-14 · 分辨率/时长选项与返回按钮

**状态**：完成

**改动文件**

- web/app/workbench/page.tsx（默认选项补齐）
- web/app/runs/[id]/page.tsx（返回历史批次按钮）
- 模型配置运行数据（provider_models id=1）

**做了什么**

- Seedance 2.0 Fast 能力扩为：分辨率 480p / 720p / 1080p，时长 4 / 5 / 6 / 8 / 10 / 12 秒。
- 工作台在未选模型时的兜底选项同步为上面的范围。
- 任务墙顶部新增「返回历史批次」，跳转 /runs。

**验证（真实回显）**

- GET /api/providers/1/models -> durations=[4,5,6,8,10,12]，resolutions=["480p","720p","1080p"]。
- npm run build 成功，8 个路由。
- /workbench、/runs、/runs/b_1a2739a28e36846f697 均 200。

**说明**

- 这是模型能力配置，不是写死的界面常量；以后做设置页后可直接在页面上改。
- 上游对每个时长/分辨率组合是否全部支持尚未逐一实测；不支持时任务会以 PROVIDER_PARAMETER 失败并显示原始错误，届时应把该模型的能力收敛到实际支持范围。

**下一步**：S10 榜单、导出、部署

---

## 2026-12-14 · S9 检测引擎与人工评分

**状态**：完成

**改动文件**

- api/app/inspector/pipeline.py（新增）
- api/app/inspector/templates/（目录，放入 PNG 即启用水印模板）
- api/app/models/orm.py（Asset.phash）
- api/app/core/db.py（SQLite 启动时自动补 phash 列）
- api/app/services/runner.py（下载后自动检测）
- api/app/routers/jobs.py（详情带检测与评分，新增 inspect / review）
- api/app/routers/batches.py（任务带 verdict 与 score）
- api/app/schemas/jobs.py
- web/lib/api.ts
- web/app/runs/[id]/page.tsx（检测抽屉与评分表单）
- web/app/globals.css

**做了什么**

- 9 项检测：时长、分辨率、码率基线、SHA256 复用、pHash 画面复用、5s 循环拼接、水印模板、响应字段、耗时异常。
- 阈值集中配置；任一 fail 判红，有 warn 判黄，否则绿；分数 100 - 40×fail - 15×warn。
- 下载完成后自动检测；也可 POST /api/jobs/{id}/inspect 重跑。
- 人工评分四维：画面质量、动作自然、主体一致、可用性，按用户 upsert。
- 任务墙卡片显示红黄绿圆点与分数，点击打开右侧抽屉：播放器、元数据、9 项检测、评分表单。

**验证（真实回显）**

- inspect j_1a2739 -> 9 项，red，20 分。
- 文件复用 fail：与 j_s5test 相同（S5 回放测试用的是同一文件，属于预期命中）。
- 画面复用 fail：pHash 距离 0。
- 水印项 pass：未配置模板，跳过；放入 PNG 后自动启用。
- 评分保存 -> {"quality":4,"motion":3,"consistency":4,"usable":4}。
- 任务详情返回 inspection 与 review；批次详情返回 verdict/score。
- npm run build 成功，8 个路由；任务墙页面 200。

**说明**

- 水印模板目录当前为空，检测会跳过；OCR 未接入，下一步可补。
- 码率与耗时基线要求 ≥3 条历史，当前样本不足，只记录不判定。
- 两条 S5 测试数据是同一视频，所以互相判重复，这是检测生效，不是误报。

**下一步**：S10 榜单、导出、部署

---

## 2026-12-14 · 全局导航与批次列表

**状态**：完成

**改动文件**

- web/components/top-nav.tsx（新增）
- web/app/layout.tsx
- web/app/runs/page.tsx（新增）
- web/app/workbench/page.tsx（去掉重复顶栏）
- web/app/globals.css

**做了什么**

- 顶部固定导航：新建测试 / 历史批次，右侧显示当前用户与退出。
- 新增 /runs 批次列表：名称、状态、任务数、创建人、创建时间，每行带「任务墙」「对比」两个入口。
- 工作台去掉重复的品牌与退出按钮，只保留页面标题。
- 两栏布局加 min-width: 0，避免窄屏下右栏被挤出。

**验证（真实回显）**

- npm run build 成功，8 个路由。
- /workbench -> 200（6086 字节）
- /runs -> 200
- /runs/b_s5test -> 200
- /compare?batch=b_s5test -> 200
- 工作台 HTML 含「历史批次」导航项
- 批次接口返回 6 条记录（3 个已完成、3 个已取消）

**说明**

- 任务墙和对比都是按批次看的，所以入口放在「历史批次」列表行内，而不是工作台表单下方。

**下一步**：S9 检测引擎与评分

---

## 2026-12-14 · 修正预估与阶段展示

**状态**：完成

**改动文件**

- api/app/services/batch_service.py
- api/app/routers/providers.py
- api/app/routers/batches.py
- api/app/routers/events.py
- web/lib/api.ts
- web/app/workbench/page.tsx
- web/app/runs/[id]/page.tsx

**做了什么**

- 预估不再写死 360 秒：按平台近 200 条成功任务算中位数，样本 ≥ 3 时用 P50，否则回退 5 分钟/波。
- 过滤 latency < 60s 的样本，避免回放/缓存任务把中位数拉低。
- 平台列表返回 p50_ms 与 sample_count，工作台显示「基于 N 条历史 P50」或「历史样本不足」。
- 创建批次返回 estimate_basis 与 estimate_samples。
- 任务墙按阶段显示：排队中 / 生成中 Xm / 下载中 Xm，每秒刷新。
- SSE 的 job.updated 增加 submitted_at，批次详情增加 submitted_at / finished_at / created_at。

**验证（真实回显）**

- GET /api/providers -> p50_ms=1231327，sample_count=1（30 秒的回放任务已被过滤）。
- POST /api/batches -> estimated_seconds=360，estimate_basis=default，estimate_samples=1。
- 批次详情 submitted_at 原始值为 2026-12-14T08:52:30+00:00。
- npm run build 成功，7 个路由；/workbench 与 /runs/b_s5test 均 200。

**说明**

- 目前库里只有 1 条有效生成记录（1231 秒），所以仍走默认估算；累计 3 条后自动切历史 P50。
- 你自测「10s 720p 约 3 分钟」这个数据点目前没有入库；如果需要，可以加一个「平台参考耗时」配置项，让估算先按人工维护的基线走。

**下一步**：S9 检测引擎与评分

---

## 2026-12-14 · S8 对比视图与同步播放器

**状态**：完成

**改动文件**

- web/app/compare/page.tsx（新增）
- web/app/globals.css（对比网格、元数据表样式）
- web/app/runs/[id]/page.tsx（顶部加对比入口）

**做了什么**

- 对比页按批次加载，列出所有已成功且有视频的任务，最多选 4 条。
- 同步播放：主播放器驱动，其余偏差超过 0.12s 自动对齐。
- 共同时间轴、逐帧 ±1（1/24s）、0.25x / 0.5x / 1x、统一静音切换。
- 局部放大：一键 2 倍居中放大，四路同步。
- 元数据对比表：平台、模型、比例、时长、分辨率、耗时、成本。
- 任务墙顶部加「对比」按钮，带批次跳转。

**验证（真实回显）**

- npm run build 成功，7 个路由，/compare 首包 105 kB。
- /compare?batch=b_s5test -> 200。
- 经反代取任务详情 -> video_url=/api/assets/a_1a273c15b6d56f1ed11/file。
- 经 3000 端口对该视频发 Range bytes=0-99 -> 206，100 字节。

**遗留**

- 局部放大是居中 2 倍，不是框选区域；框选留到 v2。
- 盲测模式（隐藏平台名）未做。
- 截图批注未做。

**下一步**：S9 检测引擎与评分

---

## 2026-12-14 · S7 工作台与任务墙前端

**状态**：完成

**改动文件**

- web/package.json、package-lock.json
- web/next.config.mjs（/api 反代到 8000）
- web/tsconfig.json
- web/app/layout.tsx、globals.css、page.tsx
- web/app/login/page.tsx
- web/app/workbench/page.tsx
- web/app/runs/[id]/page.tsx
- web/lib/api.ts

**做了什么**

- Next.js 15.5.29 + React 19，纯 CSS，不引入 UI 库。
- 登录页：账号密码，失败显示后端错误信息。
- 工作台：平台多选、模型多选、提示词、比例/时长/分辨率联动（取所选模型能力交集）、条数、任务数/耗时/成本预估。
- 提交后跳转任务墙，实时进度条与状态计数。
- 任务墙接 SSE：job.updated 局部更新，终态时全量刷新拿视频地址。
- 卡片内直接播放已下载视频，失败显示错误码与原因。
- 未登录访问自动跳转 /login。

**验证（真实回显）**

- npm run build 成功，6 个路由全部生成，首页首包 103 kB。
- 经 3000 端口访问 /login -> 200，页面含「登录」。
- 经 /api 反代登录 -> 200，返回 admin。
- 经 /api 反代取平台 -> 200，百度VOD，model_count=1。
- /workbench -> 200；/runs/b_s5test -> 200。

**修复**

- 初版 next 15.1.6 有 CVE-2025-66478 告警，升级到 15.5.29。
- 根目录误生成 package-lock.json 导致 Next 误判 workspace root，已删除。

**遗留**

- 对比视图未做（S8）。
- 设置页（平台/模型/用户）未做，目前只能调 API。
- 评分表单未做（S9）。
- 移动端只做了基础响应式，未专门适配。

**下一步**：S8 对比视图与播放器

---

## 2026-12-14 · S6 任务墙 SSE

**状态**：完成

**改动文件**

- api/app/routers/events.py（新增）
- api/app/main.py（挂载 /api/events）

**做了什么**

- GET /api/events?batch_id= 返回 text/event-stream，Cookie 鉴权。
- 每秒按 updated_at 增量查询任务，推送 job.updated（id、status、latency_ms、error_code）。
- 批次进入 done/partial/cancelled 且无新事件时，推 batch.updated 并关闭流。
- 15 秒一次 ping 心跳；客户端断开时退出循环。
- 事件带自增 id 与 +00:00 时间戳。

**验证（真实回显）**

- 连接 b_sse 后收到 ping。
- SQL 把任务改为 running，1 秒内收到 id:1 job.updated status=running。
- 改为 succeeded，收到 id:2 job.updated status=succeeded latency=12345。
- 批次置 done，收到 id:3 batch.updated，随后流正常关闭。

**遗留**

- 前端 EventSource 未接（S7）。
- Last-Event-ID 断点续传未实现；前端重连后做一次全量刷新兜底。
- 单进程每秒查库，20 个连接以内可接受；更大规模需要事件表或 Redis。

**下一步**：S7 工作台前端

---

## 2026-12-14 · S5 下载落盘与 ffprobe

**状态**：完成

**改动文件**

- api/app/services/storage.py（新增）
- api/app/services/media.py（新增）
- api/app/services/downloader.py（新增）
- api/app/routers/jobs.py（新增）
- api/app/routers/assets.py（新增）
- api/app/routers/batches.py（详情补 video_url 与 thumb_url）
- api/app/services/runner.py（成功路径接下载）
- api/app/main.py（挂载路由）

**做了什么**

- 流式下载，单文件上限 200MB，边下边算 SHA256，先写 .part 再原子替换。
- ffprobe 落库：宽、高、时长、帧率、编码、码率、完整 probe 原文。
- ffmpeg 抽第 1 秒封面，失败不阻断主流程。
- assets 表写两类记录：video 与 cover。
- runner 成功后进入 downloading，下载并解析完成才置 succeeded；失败重试 3 次后 ASSET_DOWNLOAD_FAILED。
- GET /api/assets/{id}/file 支持 Range，GET /thumb 返回封面。
- GET /api/jobs/{id} 返回任务详情与资产列表。
- POST /api/jobs/{id}/fetch-asset 用已保存的 video_url 补抓，用于恢复与历史回填。
- 批次详情的每个任务返回 video_url 与 thumb_url。

**验证（真实回显）**

- 对 S4 任务补抓：1280x720，5088 ms，24 fps，h264，1,549,294 字节，SHA256 9a5a7ea64147...
- Range bytes=100-199 -> 206，100 字节，Content-Range 100-199/1549294
- 完整文件 -> 200，1,549,294 字节；封面 -> 200，59,110 字节 image/jpeg
- 回放集成：新建 j_s5test 复用已成功任务 ID，worker 轮询成功后自动下载，30,895 ms 完成，video 与 cover 两条资产落库，批次置 done
- 两次下载同一视频 SHA256 一致，可直接作为去重依据
- 批次详情返回 /api/assets/{id}/file 与 /thumb

**遗留**

- 检测与重复判定未做（S9）。
- 封面抽取失败时没有占位图，前端需处理 thumb_url 为 null。
- 90 天清理策略未做。

**下一步**：S6 任务墙 SSE

---

## 2026-12-14 · S4 调度与百度提交/轮询

**状态**：完成

**改动文件**

- api/app/worker.py（新增）
- api/app/services/runner.py（新增）
- api/app/core/config.py（poll_intervals、max_tasks、poll_seconds）
- api/app/adapters/base.py（记录 last_request）
- api/app/adapters/baidu.py（提交时保存 last_request）

**做了什么**

- 数据库队列：按 created_at 领取 pending，用 UPDATE ... WHERE status='pending' 防止重复领取。
- 每平台独立 asyncio.Semaphore；worker 全局最多 16 个在途任务。
- 提交成功写 submitted，保存 provider_task_id、raw_request、raw_response。
- 轮询退避 10/15/20/25/30 秒；连续 3 次 unknown 判失败。
- 轮询网络异常不再消耗任务重试次数，只记录并继续等待；总超时按 submitted_at 计算，不随重试重置。
- 提交类错误：可重试最多 2 次，回 pending 重投；鉴权、审核、配额等不可重试直接失败。
- 崩溃恢复：启动时把 queued/submitted/running 放回 pending，已有 provider_task_id 的直接续轮询，不重复提交。
- 任务终态后自动刷新批次状态为 done 或 partial。
- 成功后清空 error_code 与 error_msg。

**验证（真实回显）**

- 任务 j_1a2739a28e31c046397：16:10:20 submitted，16:30:51 succeeded，latency 1,231,327 ms，retry_count 2，error 清空。
- 中途两次 httpx 轮询超时，日志显示继续等待，未被判死。
- worker 重启后 recover_stale 恢复 1 条在途任务，凭 provider_task_id 续轮询，上游 task id 未变，没有重复提交。
- 批次 b_1a2739a28e36846f697 自动置 done。
- 上游响应：720p、5s、seed 55066、completion_tokens 108,900。

**修复**

- 轮询瞬时超时原会消耗重试次数并最终失败，改为记录后继续。
- 总超时原按每次尝试重置，改为 submitted_at + timeout_s。
- Seedance 实测排队 20 分钟，900s 默认偏短；百度平台 timeout 改为 1800s，UI 默认值应为 1800。

**遗留**

- 下载与 ffprobe 未做（S5）。视频 URL 24 小时有效，窗口内必须下载。
- 取消接口未做；worker 每轮会 refresh 检查 cancelled，底层能力已就绪。
- 多 worker 的队列锁未验证（v1 单 worker）。
- latency_ms 含重试等待，不是纯上游耗时。

**下一步**：S5 下载落盘与 ffprobe

---

## 2026-12-14 · S3 批次创建与任务展开

**状态**：完成

**改动文件**

- api/app/schemas/batches.py（新增）
- api/app/services/batch_service.py（新增）
- api/app/routers/batches.py（新增）
- api/app/main.py（挂载路由）

**做了什么**

- 批次创建：按 平台 × 模型 × 数量 展开成 pending 任务。
- 校验：平台存在且启用、模型归属正确且启用、比例/时长/分辨率在模型能力内、count 1 到 5、prompt 1 到 2000 字。
- 去重：同一批次内 (provider, model) 组合不重复展开。
- 成本：支持按次与按秒两种计费单位，返回预估成本与预估耗时。
- 批次列表分页；详情返回各状态计数、总成本、任务列表。
- 时间统一输出 UTC（+00:00），详情补 created_by 用户名。

**验证（真实回显）**

- POST /api/batches -> {"batch_id":"b_1a2738b15c8e80e9a8e","job_count":2,"estimated_cost":8.0,"estimated_seconds":360}
- 批次详情 -> pending=2，cost=8.0，两条任务 status=pending，模型 Seedance 2.0 Fast
- 比例 21:9 -> 422 模型不支持比例 21:9
- 模型 999 -> 422 模型 999 不存在
- 原始响应 created_at = 2026-12-14T07:54:50.076434+00:00

**修复**

- 列表与详情时间戳补 UTC 后缀，避免前端按本地时区误读。
- 详情 created_by 之前为 null，改为查用户名返回。

**遗留**

- 批次状态固定 running，等 S6 汇总后置 done/partial。
- 取消与失败重试接口未做（S4/S6）。
- 预估耗时为粗略值（每波 300s），接入历史 P50 后再校准。

**下一步**：S4 调度与百度提交/轮询

---

## 2026-12-14 · S2 平台与模型管理

**状态**：完成

**改动文件**

- api/app/core/crypto.py（新增）
- api/app/schemas/providers.py（新增）
- api/app/routers/providers.py（新增）
- api/app/main.py（挂载路由）
- api/app/adapters/base.py（修复 ProviderConfig 缺 protocol）
- api/requirements.txt（加 cryptography）

**做了什么**

- 平台 CRUD：列表、新增、修改、停用（软删）。
- 密钥用 Fernet 加密存库，密钥由 app_secret 派生；接口只回尾号 4 位和 has_key。
- 模型 CRUD：别名、上游模型名、单价、计费单位、比例/时长/分辨率能力、参数风格。
- 连通性测试：解密 key 后走 BaiduVodAdapter.probe()，用不存在的任务 ID 探测，不产生费用。
- 所有写操作记审计日志，且不记录 key 明文。

**验证（真实回显）**

- 新增平台 -> {"id":1,"name":"百度VOD","api_key_tail":"yj1a","has_key":true,"model_count":0}
- 新增模型 -> 201，别名 Seedance 2.0 Fast，upstream doubao-seedance-2-0-fast-260128
- 连通性测试 -> {"ok":true,"message":"鉴权通过","http_status":404}
- 修改平台并发 3 -> 4，返回 model_count=1
- 修改模型单价 3.5 -> 4.0
- member 读平台列表 200，写平台 403 FORBIDDEN

**修过的 Bug**

- 首次 probe 返回 500：ProviderConfig 缺 protocol 字段，registry 取不到适配器。已在 dataclass 增加 protocol 并在构造时传入，复测通过。

**遗留**

- 平台/模型删除均为软停用，没有硬删；后续如需要硬删，先检查 jobs 引用。
- 列表未分页，平台数量少，暂不需要。
- 本地开发库已有测试数据：admin 与 tester（密码见本机，不入仓库）、平台 id=1、模型 id=1。

**下一步**：S3 批次创建与任务展开

---

## 2026-12-14 · S1 项目骨架与登录

**状态**：完成

**改动文件**

- api/app/core/config.py
- api/app/core/db.py
- api/app/core/errors.py
- api/app/core/security.py
- api/app/models/orm.py
- api/app/schemas/auth.py
- api/app/schemas/users.py
- api/app/deps.py
- api/app/services/seed.py
- api/app/routers/auth.py
- api/app/routers/users.py
- api/app/main.py
- api/requirements.txt
- run-api.ps1

**做了什么**

- FastAPI 骨架，10 张表一次性建好。
- SQLite WAL + busy_timeout + foreign_keys，启动自动建表、自动种子 admin。
- argon2id 密码哈希，JWT 放 HttpOnly Cookie，7 天有效。
- 登录失败 5 次锁 10 分钟；错误统一 error 信封。
- 用户管理：建号、改角色、停用、重置密码；最后一个管理员不可降级或停用，不能停用自己。
- 改密接口；审计日志记录登录、建号、改密。

**验证**

- GET /api/health -> {"status":"ok","version":"0.1.0","env":"dev"}
- 登录 admin -> must_change_password=true
- 错误密码 -> 401 AUTH_FAILED
- 建号 tester -> 201
- 改密后新密码可登录，must_change_password=false
- member 访问 /api/users -> 403
- admin 降级自己 -> 422；停用自己 -> 422
- PRAGMA journal_mode = wal；10 张表存在；审计日志 6 条

**遗留**

- 改密后旧 JWT 在过期前仍有效，v2 加 token 版本号。
- 未接 Alembic，当前 create_all。

**下一步**：S2 平台与模型管理

---

## 2026-12-14 · 项目启动

- 完成九份设计与接口文档。
- 百度 VOD Seedance 适配器实测跑通（cgt-20261214151631-negvt，303 秒，720p/24fps/5.088s）。

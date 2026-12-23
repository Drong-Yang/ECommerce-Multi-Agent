# 电商多智能体协同运营平台

**把一次客服咨询转成有据可查的售后 Wiki 和消费者 FAQ。** 商品研究员和规则研究员分头查证。遇到资料缺口，监督者只安排相关岗位补查。运营人员可以追溯原文，分别审核和发布两份内容。

[快速启动](#快速启动) · [工作台截图](#工作台截图) · [三个业务场景](#演示三个场景) · [系统架构](#系统架构) · [网关与用量](#网关与用量) · [测试与评估](#测试与评估) · [技术说明](docs/多智能体协同技术说明.md)

![从耳机拆封退货咨询生成两份内容。发布后，客服可直接复用唯一命中的 Wiki 答复，FAQ 则提供参考。](docs/diagrams/customer-to-content.svg)

**技术栈**　Python 3.13 · FastAPI · LangGraph · PostgreSQL · Milvus · MCP · DeepSeek · Vue 3 / React

## 工作台截图

以“耳机拆封后能退吗？”为例，运营人员先核对来源和计划预算，确认执行后再检查两个任务的进度。下图来自当前工作台的模拟模式，使用本地样例资料。

![运营协同工作台显示计划 Token 上限、已确认的来源以及 Wiki 和 FAQ 两项任务](docs/images/08-handoff.png)

[计划预览](docs/images/14-plan-preview.png) · [Wiki 审核](docs/images/02-wiki-review.png) · [客服复问](docs/images/04-wiki-reuse.png) · [主推评议](docs/images/09-debate.png) · [预算拦截](docs/images/13-token-budget.png)

## 三组对照实验

| 验证问题 | 同一批输入下的结果 |
| --- | --- |
| 客服能否复用审核过的答复？ | 补充资料、审核问法和别名后，80 条模拟咨询中缺少依据的问法从 **71 条降到 5 条**。其余 75 条直接命中 Wiki。 |
| 规划器能否同时处理拆封退货和运费问题？ | 这条需求初测时触发了备用流程。调整岗位顺序、合并同岗任务并约束字段后，同一批合成需求的计划校验通过数从 **9/10 增至 10/10**。 |
| 同一份计划预览并发提交两次，会调用几次规划器？ | 在同一进程内按账号和幂等键合并请求。20 组双请求下，模拟规划器调用从 **40 次降到 20 次**，两版都保存了 20 个计划。 |

![80 条模拟咨询的路由变化。66 条补证后获得答复，9 条从普通检索转为复用，5 条暂缓处理。](docs/diagrams/wiki-replay.svg)

[实验记录](docs/validation.md)中的内容规划数据来自 DeepSeek 同题复测，初测没有保留触发备用流程的原始响应。Wiki 和并发预览可用[离线脚本](scripts/verify_readme.py)复核。这 [80 条问法](knowledge/wiki-drill/README.md)参与过知识整理，命中比例无法代表新问题的表现。

## 快速启动

本仓库提供 Windows PowerShell 启停脚本。准备好 **Python 3.13、uv、Node.js 24 和 Docker Desktop**，等待 Docker 的 Linux 容器引擎就绪。已经下载源码时跳过前两行。

```powershell
git clone https://github.com/Drong-Yang/ECommerce-Multi-Agent.git
cd ECommerce-Multi-Agent

Push-Location backend
uv sync --frozen
Pop-Location

Push-Location frontend-ops
npm.cmd ci
Pop-Location

.\start.cmd -SkipVoice
```

1. 首次启动会生成本机配置并启动 PostgreSQL。模拟模式使用仓库自带的商品与售后资料，无需配置云服务。
2. 等待 [健康检查](http://127.0.0.1:8015/health) 返回 `healthy`，打开 [运营工作台](http://127.0.0.1:5185)，注册并登录。接口可在 [FastAPI 文档](http://127.0.0.1:8015/docs) 查看。
3. 想直接看多角色讨论，进入「运营协同」，点击「主推决策 → 生成协作计划 → 确认并执行」。这个示例无需先创建咨询。

切换模式前运行 `.\stop.cmd`。需要一起停止本项目的容器时使用 `.\stop.cmd -StopInfrastructure`，数据卷会保留。若前端能打开但健康检查返回 `503`，请检查 Docker Desktop 是否就绪，并在仓库根目录运行 `docker compose --profile vector ps -a` 查看服务状态。

## 演示三个场景

以下三个场景都能在模拟模式下运行。模拟模式使用固定响应和示例知识，真实模型的规划与评议结果可能不同。

### 1. 同一条咨询，生成内部 Wiki 和消费者 FAQ

先在「客服试聊」问“耳机拆封后能退吗？”，然后进入「运营协同」，点击「咨询转内容」。

> 分析最近客户关于耳机拆封退货的咨询，整理一份售后 Wiki 草稿，并撰写一篇面向消费者的 FAQ。

点击「生成协作计划」，系统在当前账号最近更新的 50 个会话中查找相关提问，合并重复问法并展示频次。预览时能看到咨询分析、售后 Wiki 和消费者 FAQ 三项分工，也能查看计划的 Token 上限。

![确认执行之前核对三项分工、计划上限和勾选的原始咨询](docs/images/14-plan-preview.png)

在「咨询来源」选中这条提问，点击「确认并执行」。回到[已分派的计划](#工作台截图)，售后 Wiki 进入人工审核，消费者 FAQ 等待选题。

**发布后的区别**　FAQ 可作为客服回答的参考素材。售后 Wiki 的标准问题或已审别名在当前账号、有效快照下唯一命中时，客服直接复用审定答复，跳过本轮向量检索和回答模型。模型辅助回答只能作为线索，制作 Wiki 时还需独立资料。

<details>
<summary>查看流程图 · 从最近 50 个会话中选择线索，分派 Wiki 和 FAQ</summary>

![运营确认咨询来源后，两项任务共用线索，分别进入审核和选题。](docs/diagrams/02-dispatch.svg)

[查看大图](docs/diagrams/02-dispatch.svg) · [Mermaid 流程定义](docs/diagrams/02-dispatch.mmd)

</details>

<details>
<summary>查看咨询来源、Wiki 审核、发布和客服复问截图</summary>

**核对草稿**　检查引用、适用范围、标准回复和处理步骤。可以修改后再批准。

![售后 Wiki 核对表单与已选依据](docs/images/02-wiki-review.png)

**单独发布**　在「内容资产」确认标准回复与来源，再发布为售后 Wiki。已发布条目可撤回。

![内容资产中的已发布 Wiki 和验证入口](docs/images/03-wiki-published.png)

**再次提问**　点击「去客服验证」，确认问题并发送。命中后可回到对应的 Wiki 版本。

![新会话明确命中已审核的标准答复](docs/images/04-wiki-reuse.png)

</details>

### 2. 有的岗位已经完成，另一个岗位还缺依据

在「运营协同」输入 **SC-PB27的重量、售后运费 FAQ**，确认执行并打开消费者 FAQ。展开「协作分工」，查看商品研究、规则研究和补查记录。

下图中，商品研究员已经找到了重量。规则研究员缺少退货运费依据，监督者只改写了该岗位的检索词。第一次补查新增了两条规则，分别涉及质量问题和无理由退货。完成的商品研究结果得以保留。

![商品与规则两路研究汇合后仅为规则岗位补查两条资料](docs/images/12-replan.png)

补查限定在原知识快照与商品范围内，最多两轮。无新增依据时不重复派发同一岗位。预算用尽、资料仍冲突或服务异常时，工作流暂停，请运营人员核对缺口。继续选题后，正文仍要经过质检、事实校验和人工审核。

<details>
<summary>查看流程图 · 哪些岗位需要补查，什么时候转人工</summary>

![仅重跑取得新证据的岗位。补查次数用尽或服务异常时，暂停并交给运营核对。](docs/diagrams/03-replanning.svg)

[查看大图](docs/diagrams/03-replanning.svg) · [Mermaid 流程定义](docs/diagrams/03-replanning.mmd)

</details>

<details>
<summary>查看双路研究、事实检查与人工审稿</summary>

![商品研究和规则研究分别列出依据，下游岗位据此选题和撰写](docs/images/10-research.png)

以单独的商品重量 FAQ 为例，审核页保留正文版本、事实检查结果和退稿入口。

![一条 FAQ 通过关键事实检查后等待人工审核](docs/images/11-review.png)

</details>

### 3. 两票对一票，为什么系统仍然暂停？

在「运营协同」点击 **主推决策**，生成计划并确认执行。示例要求为经常出差的商务人士在 SC-PB10 和 SC-PB27 之间选一款主推。

- 首轮独立评议。商品专家倾向更大容量，用户需求分析师倾向更轻的型号，运营策略专家看重价格。每人都要给出理由和引用。
- 若意见有效但存在分歧或弃权，各岗位读取上一轮意见，再独立复议一次。涉及登机、退货等规则时增加规则专家。
- 只有全部有效意见一致且无人弃权才自动形成推荐。图中的两轮都存在异议，因此保留全部意见并等待人工裁决。引用无效或评议失败也转人工处理。

![商品、用户和运营三个角色在两轮评议后仍有分歧，等待人工裁决](docs/images/09-debate.png)

评议仅用于有明确选择意图且包含 **2 至 4 个可识别型号** 的需求。单纯对比参数可以直接走内容流程。推荐结论会作为写作方向传给后续任务，产品参数和政策仍需独立核实。模拟模式用固定取舍规则复现分歧，真实模型也可能首轮达成一致。

<details>
<summary>查看流程图 · 首轮评议、交叉复议和人工裁决</summary>

![首轮分歧触发复议。仍有分歧时保留意见，等待人工裁决。](docs/diagrams/04-debate.svg)

[查看大图](docs/diagrams/04-debate.svg) · [Mermaid 流程定义](docs/diagrams/04-debate.mmd)

</details>

<details>
<summary>查看三项分工的计划预览 · 主推决策、消费者 FAQ 和商品文章</summary>

下图使用另一条合成需求，要求在评议后继续生成两份内容。

> 面向经常出差的商务人士，在 SC-PB10 和 SC-PB27 中选一款主推。按照结论撰写选购指南，并为消费者整理退货运费 FAQ。

这张截图来自模拟模式。预览列出多方评议、消费者 FAQ 和商品文章三项任务，确认后才会执行。页面上显示的是计划上限，不能据此计算实际用量。

![模拟模式的三项分工、预算上限和确认执行入口](docs/images/07-supervisor.png)

</details>

早期版本的客服、Wiki 与图文演示可见 [Bilibili](https://www.bilibili.com/video/BV1vEyHz1EPn/) 和 [飞书](https://my.feishu.cn/wiki/KJ42wpvOtiqWuYkqjmkc1hFcnue)。

## 系统架构

**全局规划器**决定需要交付哪些内容，哪些任务要等主推决策完成。**内容规划器**为 FAQ 和文章分配研究岗位，汇总证据，按需补查，再进入选题、写作与审核。普通客服问答可以直接检索或复用已审答复。

![主应用协调客服、专家评议和 LangGraph 内容任务，直连独立知识 MCP。外部 HTTP 客户端通过可选网关接入。](docs/diagrams/05-system.svg)

[查看大图](docs/diagrams/05-system.svg) · [Mermaid 流程定义](docs/diagrams/05-system.mmd)

图中展示独立检索模式。默认演示在主应用内检索，无需启动独立 MCP 服务和 HTTP 网关。语音、图片和向量化按需配置。

<details>
<summary>查看协作总览 · 全局分派、内容分工和人工审核</summary>

![运营确认计划后，系统按需组织评议，分派客服、Wiki、文章或自由创作任务，已审内容供客服复用。](docs/diagrams/01-overview.svg)

[查看大图](docs/diagrams/01-overview.svg) · [Mermaid 流程定义](docs/diagrams/01-overview.mmd)

</details>

各场景的流程图可在[演示部分](#演示三个场景)展开。详细状态和调用预算见[多智能体协同技术说明](docs/多智能体协同技术说明.md)。

| 协作环节 | 执行方式 | 代码入口 |
| --- | --- | --- |
| 任务分解 | 全局监督者输出工作流级任务，内容监督者再拆分研究、选题、写作和评审目标 | [全局规划](backend/app/fusion/operation_plan.py) · [内容监督者](backend/app/fusion/supervisor.py) |
| 角色分配 | 服务端校验角色、数量和候选型号。确认后并发发起独立任务，FAQ 与文章由内容队列逐项推进 | [跨模块调度](backend/app/fusion/operations.py) · [运行器](backend/app/fusion/runtime.py) |
| 通信与恢复 | 跨模块传递父计划、咨询轮次、线索与子任务 ID。图内分支各自写入研究结果，PostgreSQL 保存检查点 | [内容图](backend/app/fusion/workflow.py) · [持久化](backend/app/fusion/repository.py) |
| 按需返工 | 仅为缺口岗位重写检索词，按引用 ID 去重，核验快照和来源 | [补查逻辑](backend/app/fusion/replanning.py) · [知识服务](backend/app/fusion/knowledge.py) |
| 平级讨论 | 同轮独立提交，跨轮交换结构化意见。保留引用、异议和人工决定 | [评议与裁决](backend/app/fusion/debate.py) |
| 审核与复用 | 核对型号、数值、单位和部分规则条件。已审内容独立发布，可撤回与修订 | [事实检查](backend/app/fusion/facts.py) · [Wiki](backend/app/fusion/support_wiki.py) · [FAQ](backend/app/fusion/faq.py) |

### 工作台的六个入口

| 入口 | 可以做什么 |
| --- | --- |
| 客服试聊 | 文字或实时语音咨询，查看[商品原文与引用](docs/images/01-catalog-rag.png)，将问题转成线索 |
| 运营协同 | 预览任务拆解，确认来源，查看各任务进度，参与主推裁决 |
| 内容任务 | 人工选题、修改与退稿、审核 Wiki、检查事实与版本 |
| 内容资产 | 发布、修订或撤回 FAQ 与 Wiki，回到客服会话验证复用 |
| 自由创作 | 独立创作或接收运营计划分派，继续选题、撰写、审稿和配图 |
| 模型用量 | 按计划或会话查看角色、推理强度、输入输出、估算费用、预留与拦截记录 |

<details>
<summary>查看商品原文、自由创作选题与语音状态入口</summary>

在「客服试聊」询问“SC-PB27 多重？”，展开检索结果，可以对照商品原文中的净重 568 克。

![客服试聊中 SC-PB27 的重量答复与商品原文](docs/images/01-catalog-rag.png)

在「自由创作」输入通勤与出差的选购主题，提交内容要求后，工作流停在「选择选题」，由运营人员决定写作方向。

![当前自由创作面板显示历史记录和待选题列表](docs/images/05-creative-studio.png)

「客服试聊」右侧可以检查语音接入状态。截图来自未启动 RTC 的文字工作台，没有发起通话。实际语音环境的配置见[接入指南](docs/MANUAL_ACCEPTANCE.md)。

![客服试聊首页的示例提问与实时语音状态检查入口](docs/images/06-voice-entry.png)

</details>

## 网关与用量

工作台通过 LLM 网关调用文本模型，各分支共享所属计划、独立任务或会话的预算。外部应用如需查询知识或生成待审草稿，可以通过单独的 HTTP 网关调用 MCP 工具。

| 入口 | 负责什么 | 使用条件 |
| --- | --- | --- |
| [统一 LLM 网关](backend/app/services/llm_gateway.py) | 按角色切换推理强度。用 [PostgreSQL 行锁](backend/app/fusion/usage.py) 预留额度，释放锁后请求模型，按回执结算 | 主进程内执行，覆盖文本模型。图片、向量化和通话单独计费 |
| [只读知识 MCP](backend/app/fusion/knowledge_node.py) · 9115 | 返回片段编号与内容哈希。[主应用](backend/app/fusion/remote_knowledge.py) 核对用途、商品和快照后取原文 | 多客户端共享知识时启用，主应用可直接连接 |
| [HTTP → MCP 网关](backend/app/fusion/http_bridge.py) · 8115 | 面向普通 REST 客户端，只开放检索和本人 Wiki 任务的待审草稿 | 可选进程，需限定权限的工具令牌。维护和发布不经此入口 |

例如，计划还剩 1,000 Token，两项研究各申请 650。第一项预留后只剩 350，第二项被拦截。第一项实际使用 150，结算后可用额度回到 850。若缺少用量回执，系统保留预留额度，等待核对。

<details>
<summary>查看预留与结算流程，以及工作台拦截截图</summary>

![预览先合并同键请求，网关再执行预算检查和用量结算](docs/diagrams/06-budget.svg)

[查看大图](docs/diagrams/06-budget.svg) · [Mermaid 流程定义](docs/diagrams/06-budget.mmd)

下图来自独立的预算测试，启用真实请求路径并将预算设为 1 Token。页面显示待申请 17,992，实际拦截 1 次，已确认用量为 0。请求在发送前被拒绝，测试没有产生模型费用。

![模型用量页展示预算拦截、跟踪编号、角色与推理策略](docs/images/13-token-budget.png)

</details>

[网关启动与验证记录](docs/模型网关与独立MCP实测.md) · [命令行客户端](scripts/mcp_client.py) · [用量面板](frontend-ops/src/UsagePanel.vue)

## 模型与部署

先运行一次模拟模式生成 `.env` 和 `backend/.env`，再停止服务。参照 [配置示例](backend/.env.example) 将所需字段补充到本机 `backend/.env`，保留已生成的数据库口令和应用密钥。填写真实配置后，模型、向量化、图片和 RTC 服务可能产生费用。请使用允许提交给对应服务的需求和候选资料。

| 能力 | 配置与行为 |
| --- | --- |
| 统一文本模型 | `DEEPSEEK_API_KEY`、`DEEPSEEK_MODEL=deepseek-flash`。所有工作台文本生成经 [LLM 网关](backend/app/services/llm_gateway.py) 计量。模拟模式无模型开销 |
| 规划、补查、评议 | 默认 `high`。`DEEPSEEK_SUPERVISOR_EFFORT` 为共同默认值 |
| 商品和规则研究、知识补答、Wiki、质检 | 默认 `low`。`DEEPSEEK_REASONING_EFFORT` 控制知识补答 |
| 追问判断、知识库答复、选题、写作、配图要点 | 默认关闭思考。可用 `FUSION_EFFORT_角色大写名` 逐岗调整 |
| 预算与成本 | `FUSION_TOKEN_BUDGET=120000`，可在「运营协同」按计划调低。参见[估价与并发扣减规则](docs/模型网关与独立MCP实测.md) |
| 向量检索 | 配置 `EMBEDDING_MODEL`、`EMBEDDING_DIMENSIONS` 及向量服务密钥。`EMBEDDING_API_KEY` 未单独配置时沿用 `ARK_API_KEY` |
| 可选配图与语音 | 图片服务使用 `IMAGE_API_KEY` 和 `IMAGE_MODEL` 等字段。语音需要单独配置 RTC、语音助手和回调 |

### 独立知识服务与 HTTP → MCP 网关

当前 Milvus 快照已就绪时，可用 `.\start.cmd -Live -WithVector -SkipVoice -WithMcp` 启动主应用与独立只读检索服务。将最后的 `-WithMcp` 换为 `-WithGateway` 时，同时启动独立 REST 网关。网关只开放检索与待审草稿工具，独立于工作台主流程。切换模式前先执行 `.\stop.cmd`。见[启动命令、演示脚本与验证记录](docs/模型网关与独立MCP实测.md)。

### 真实模型与 Milvus

首次建索引时执行以下步骤。同步索引会调用 Embedding 服务。已有匹配索引时，可直接执行最后一条启动命令。

```powershell
docker compose --profile vector up -d --wait
Push-Location backend
.\.venv\Scripts\python.exe -m app.fusion.knowledge --sync-milvus
Pop-Location

.\start.cmd -Live -WithVector -SkipVoice
```

健康检查应返回 `mock=false` 和 `retrieval_mode=milvus`。这表明运行模式及检索配置已切换，外部模型的可用性还需要用具体请求验证。若只需真实模型配合本地检索，可先以模拟模式激活样例快照，停止后运行 `.\start.cmd -Live -SkipVoice`。详见[知识快照与索引](knowledge/snapshots/README.md)。

<details>
<summary>实时语音、MCP 客户端与端口</summary>

**实时语音**　按[语音指南](docs/MANUAL_ACCEPTANCE.md)准备 RTC 和 ngrok 配置。在 `frontend-voice` 执行 `npm.cmd ci` 和 `npm.cmd run build`。停止文字服务后，从仓库根目录预检，成功后再启动。

```powershell
.\start-voice.cmd -NgrokExe (Get-Command ngrok).Source -CheckOnly
.\start-voice.cmd -NgrokExe (Get-Command ngrok).Source
```

在 [语音模式工作台](http://127.0.0.1:5178) 登录，从客服试聊打开语音渠道并手动拨号。结束时先挂断，再运行 `.\stop-voice.cmd`。

| 服务 | 端口 |
| --- | --- |
| 文字工作台 / API | `5185` / `8015` |
| 语音模式工作台 / 通话页 / API | `5178` / `5179` / `8010` |
| 语音回调网关 / 本机隧道检查 | `8011` / `4041` |
| PostgreSQL / Milvus / Milvus 健康检查 | `55435` / `19535` / `29095` |

**MCP 工具**　工作台用户可通过 `POST /api/v1/mcp/token` 领取短期凭证。各入口按权限范围提供工具。

- `/mcp/knowledge/` 通过 `search_knowledge` 检索证据和快照 ID。
- `/mcp/operations/` 支持 `search_knowledge` 和 `create_wiki_draft`，可为本人已有的 Wiki 任务生成待审草稿。
- `/mcp/maintenance/` 仅供指定维护账号通过 `request_reindex` 和 `get_reindex_job` 提交、查询索引任务。

```powershell
.\backend\.venv\Scripts\python.exe scripts\mcp_client.py --username demo search 'SC-PB27 多重' --sku SC-PB27
.\backend\.venv\Scripts\python.exe scripts\mcp_client.py --username demo draft 'Wiki任务ID' --evidence-id '证据ID'
```

将 `demo` 换成本机账号，按提示输入密码。使用维护入口前，在 `FUSION_MCP_INDEX_OPERATORS` 指定允许运维的账号 UUID 并重启后端。维护任务只能操作已准备的 Milvus 快照，可能产生向量化费用。详见 [MCP 接口](backend/app/fusion/mcp_tools.py) 和[客户端脚本](scripts/mcp_client.py)。

</details>

## 测试与评估

已安装后端依赖时，从完整 Git 克隆的项目根目录执行以下命令。脚本使用内存或临时 SQLite，读取旧版预览函数，对照当前工作区。全程使用本地样例，无需启动 Docker 或填写模型密钥。

```powershell
.\backend\.venv\Scripts\python.exe -B scripts\verify_readme.py
```

压缩包或浅克隆可以加 `--wiki-only` 单独复核知识路由。内容规划两轮的角色及缺失要点见[历史记录](docs/validation.md)。

| 测试范围 | 最近一次记录 | 验证内容 |
| --- | --- | --- |
| 后端回归 | 295 项通过 | 模拟生成、独立 PostgreSQL 测试库，覆盖按岗重试、人工恢复、引用校验、账号隔离和幂等执行 |
| 原创作流程回归 | 13 项通过 | 选题、写作和评审的原有行为 |
| 工作台、语音前端与回调网关 | 40 项通过 | 页面状态、版本冲突、前端接口和流式事件。Vue 生产构建通过 |
| Windows 脚本 | 7 项通过 | 进程识别、启停脚本解析、离线预检 |
| 模型预算与独立 MCP | [实测通过](docs/模型网关与独立MCP实测.md) | 并发预留、拦截、用量回执、网关权限及 Wiki 人工审核 |
| DeepSeek 全局规划 | 8/8 条合成需求通过 | `high` 下核对角色集合及关键目标词 |
| DeepSeek 补查与评议 | 2 个合成场景修正后通过 | 只有规则岗位补查，以及三位专家对满足预算和重量约束的型号达成一致 |

真实模型结果来自小规模合成用例，不能据此推算线上准确率。首次联测发现研究员会把别的岗位的要点算作自己的缺口，个人重量偏好也会误触发规则专家。分别修订角色提示词和触发条件后，以同样的输入复测。详见[评测过程与边界](docs/多智能体协同技术说明.md)。

**本地回归**　先启动本项目 PostgreSQL。后端脚本会创建或使用本地 `commerce_fusion_test` 测试库，模型采用模拟模式。

```powershell
.\backend\.venv\Scripts\python.exe scripts\run_tests.py
node --test --test-isolation=none frontend-ops/src/*.test.js frontend-voice/src/fusion-voice.test.cjs scripts/callback-gateway.test.cjs
Push-Location frontend-ops
npm.cmd run build
Pop-Location
```

<details>
<summary>可选的付费模型评测与浏览器验收</summary>

以下命令使用已配置的 DeepSeek 服务，发送脚本内置的合成用例。

```powershell
.\backend\.venv\Scripts\python.exe scripts\eval_operations.py --live
.\backend\.venv\Scripts\python.exe scripts\eval_collaboration.py --live
.\backend\.venv\Scripts\python.exe scripts\eval_supervisor.py --live --effort high
```

[浏览器验收脚本](scripts/ui_smoke.cjs) 使用 Playwright 和 Edge。请连接独立测试库的模拟服务，确保 `mock=true`、`retrieval_mode=sample`，并设置 `FUSION_API`、`FUSION_WEB` 和对应的前端代理 `FUSION_API_TARGET`。脚本会用测试账号验证发布、复用、撤回、跨模块分派以及窄屏人工裁决。

</details>

## 实现边界

- 主应用使用单个调度进程，知识 MCP 和 HTTP 网关可独立运行。重启时，未完成的分派会标为中断，运营人员需先核对子任务，避免重复调用外部服务。
- 研究与评议岗位可以共用同一个模型。系统校验引用、型号和部分事实条件，仍需人工判断理由与语义是否充分。
- 内置语料为虚构商品和示例规则。「发布」指将审定内容加入当前工作台可用的客服知识，平台不执行真实订单、退款或外部渠道发布。

## 代码与文档

| 目录 | 阅读入口 |
| --- | --- |
| [backend/app/fusion](backend/app/fusion/) | [协同接口](backend/app/fusion/operations.py) · [咨询与内容接口](backend/app/fusion/api.py) · [协作测试](backend/tests/test_operations.py) |
| [frontend-ops](frontend-ops/) | [运营协同面板](frontend-ops/src/OperationsPanel.vue) · [工作台](frontend-ops/src/App.vue) |
| [frontend-voice](frontend-voice/) | 实时语音通话与字幕 |
| [knowledge](knowledge/) | [快照说明](knowledge/snapshots/README.md) · [售后 Wiki](docs/SUPPORT_WIKI.md) · [FAQ 复用](docs/FAQ_REUSE_GUIDE.md) |
| [docs](docs/) | [协同设计与验收](docs/多智能体协同技术说明.md) · [早期产品需求](docs/01_PRD_电商运营Agent融合方案.md) · [初始技术方案](docs/02_技术与架构_电商运营Agent融合方案.md) · [历史验收记录](docs/MANUAL_RESULTS.md) |
| [scripts](scripts/) | 本地配置、启停、回归测试和模型评测 |

[第三方代码与素材来源](THIRD_PARTY_NOTICES.md) · [独立项目：Agent 与 LLM 自动化评测平台](https://github.com/Drong-Yang/agent-evaluation-workbench)

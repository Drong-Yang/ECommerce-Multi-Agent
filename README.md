# 电商多智能体协同运营平台

**客服刚答过一个售后问题，下一位同事怎样才能放心复用？** 运营人员选定咨询、确认分工。系统在同一版资料上核对商品与规则，分别生成内部 Wiki 和消费者 FAQ。审核人员可以追到原文、退回修改，也可以只发布证据充分的部分。

[运行本地演示](#快速启动) · [三个业务场景](#演示三个场景) · [系统架构](#系统架构) · [网关与用量](#网关与用量) · [复核结果](#测试与评估)

![从退货运费咨询到客服 Wiki 和消费者 FAQ，80 条固定问法中 75 条复用已审答复、5 条待补证](docs/diagrams/customer-to-content.svg)

**技术栈**　Python 3.13 · FastAPI · LangGraph · PostgreSQL · Milvus · MCP · DeepSeek · Vue 3 / React

## 三组对照实验

| 问题 | 改动 | 固定输入下的结果 |
| --- | --- | --- |
| 拆封退货和运费同时出现，规划器遗漏售后规则 | 约束角色顺序、合并同岗任务、校验字段 | 同一组 10 条合成需求，内容计划通过 **9/10 → 10/10** |
| 客服遇到相同问法仍然缺少依据 | 补全证据，审核标准答复与别名，冲突内容暂缓发布 | 80 条模拟咨询中无依据的问法 **71 → 5**，另 75 条直接命中已审 Wiki |
| 同一预览被并发提交，落库前已经计算两次 | 按账号、幂等键合并同一进程内的重复预览 | 20 组双请求，模拟规划器调用 **40 → 20**，两版均保存 20 个计划 |

[逐条结果与复现条件](docs/validation.md) · [离线复核脚本](scripts/verify_readme.py) · [80 条演练资料](knowledge/wiki-drill/README.md)

第一组来自 DeepSeek 同题复测，后两组在本地隔离环境运行。数据反映已知样本的回归结果。评估陌生问法和实际账单还需要独立留出集与线上流量。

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

不配置云服务也能跑通下列流程。模拟模式使用固定响应与示例知识，真实模型的规划和评议结果可能不同。


### 1. 同一条咨询，生成内部 Wiki 和消费者 FAQ

先在「客服试聊」问 **耳机拆封后能退吗？** 然后进入「运营协同」，输入以下需求。

> 汇总近期耳机拆封退货咨询，整理售后 Wiki 和消费者 FAQ。

系统在当前账号最近更新的 50 个会话中查找相关提问，合并重复问法并展示频次。选定一条合格咨询后确认执行。两项内容任务共享同一条线索，分别保留自己的进度和审核结果。点击任务可以展开处理，也能返回所属计划。

![一条已确认的咨询关联到待审核的 Wiki 草稿和待选题的 FAQ](docs/images/08-handoff.png)

**发布后的区别**　FAQ 可作为客服回答的参考素材。售后 Wiki 的标准问题或已审别名在当前账号、有效快照下唯一命中时，客服直接复用审定答复，跳过本轮向量检索和回答模型。模型辅助回答只能作为线索，制作 Wiki 时还需独立资料。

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
<summary>查看双路研究、事实检查与人工审稿</summary>

![商品研究和规则研究分别列出依据，下游岗位据此选题和撰写](docs/images/10-research.png)

以单独的商品重量 FAQ 为例，审核页保留正文版本、事实检查结果和退稿入口。

![一条 FAQ 通过关键事实检查后等待人工审核](docs/images/11-review.png)

</details>

### 3. 两票对一票，为什么系统仍然暂停？

> 面向经常出差的商务人士，在 SC-PB10 和 SC-PB27 中选一款主推。按照结论撰写选购指南，并为消费者整理退货运费 FAQ。

这条需求会产生三个任务。专家先从商品、用户和运营三个角度给出推荐。确定主推型号后，内容团队分别准备选购指南和 FAQ。运营人员可以在执行前核对分工，在意见不一致时裁决，在发布前检查原始依据。

![DeepSeek high 将一条运营需求拆成多方评议、消费者 FAQ 和商品文章](docs/images/07-supervisor.png)

*本图来自 DeepSeek `high` 对合成需求的实际规划，停在确认执行前。对应流程也支持本地模拟。*

在「运营协同」选择 **主推决策**。示例要求为经常出差的商务人士在 SC-PB10 与 SC-PB27 之间做选择。

- 首轮独立评议。商品专家倾向更大容量，用户需求分析师倾向更轻的型号，运营策略专家看重价格。每人都要给出理由和引用。
- 若意见有效但存在分歧或弃权，各岗位读取上一轮意见，再独立复议一次。涉及登机、退货等规则时增加规则专家。
- 只有全部有效意见一致且无人弃权才自动形成推荐。图中的两轮都存在异议，因此保留全部意见并等待人工裁决。引用无效或评议失败也转人工处理。

![商品、用户和运营三个角色在两轮评议后仍有分歧，等待人工裁决](docs/images/09-debate.png)

评议仅用于有明确选择意图且包含 **2 至 4 个可识别型号** 的需求。单纯对比参数可以直接走内容流程。推荐结论会作为写作方向传给后续任务，产品参数和政策仍需独立核实。模拟模式用固定取舍规则复现分歧，真实模型也可能首轮达成一致。

早期版本的客服、Wiki 与图文演示可见 [Bilibili](https://www.bilibili.com/video/BV1vEyHz1EPn/) 和 [飞书](https://my.feishu.cn/wiki/KJ42wpvOtiqWuYkqjmkc1hFcnue)。

## 系统架构

**两个层次的规划解决不同问题。** 全局规划器选择交付物、执行顺序和依赖关系。内容规划器决定哪些岗位需要研究、在哪里汇合，何时进入人工审核。普通客服问答可以直接检索或复用已审答复。

![主 API 直连独立知识 MCP，外部 HTTP 客户端通过可选网关接入，文本生成统一计量](docs/diagrams/05-system.svg)

图中展示独立检索模式。默认演示可在主应用内检索，语音、图片和向量化按需配置。

| 协作环节 | 执行方式 | 代码入口 |
| --- | --- | --- |
| 任务分解 | 全局监督者输出工作流级任务，内容监督者再拆分研究、选题、写作和评审目标 | [全局规划](backend/app/fusion/operation_plan.py) · [内容监督者](backend/app/fusion/supervisor.py) |
| 角色分配 | 服务端校验角色、数量和候选型号。确认后并发发起独立任务，FAQ 与文章由内容队列逐项推进 | [跨模块调度](backend/app/fusion/operations.py) · [运行器](backend/app/fusion/runtime.py) |
| 通信与恢复 | 跨模块传递父计划、咨询轮次、线索与子任务 ID。图内分支各自写入研究结果，PostgreSQL 保存检查点 | [内容图](backend/app/fusion/workflow.py) · [持久化](backend/app/fusion/repository.py) |
| 按需返工 | 仅为缺口岗位重写检索词，按引用 ID 去重，核验快照和来源 | [补查逻辑](backend/app/fusion/replanning.py) · [知识服务](backend/app/fusion/knowledge.py) |
| 平级讨论 | 同轮独立提交，跨轮交换结构化意见。保留引用、异议和人工决定 | [评议与裁决](backend/app/fusion/debate.py) |
| 审核与复用 | 核对型号、数值、单位和部分规则条件。已审内容独立发布，可撤回与修订 | [事实检查](backend/app/fusion/facts.py) · [Wiki](backend/app/fusion/support_wiki.py) · [FAQ](backend/app/fusion/faq.py) |

### 四张协作流程图

点击缩略图可查看原图。协作与架构图保留 [Mermaid 源文件](docs/diagrams/)，详细状态与调用预算见 [多智能体协同技术说明](docs/多智能体协同技术说明.md)。

| 全局调度与内容分工 | 一次咨询产生两项任务 |
| :---: | :---: |
| [![多智能体协作总览](docs/diagrams/01-overview.svg)](docs/diagrams/01-overview.svg) | [![咨询到 Wiki 与 FAQ](docs/diagrams/02-dispatch.svg)](docs/diagrams/02-dispatch.svg) |
| **补查与人工确认** | **平级讨论与裁决** |
| [![局部重规划](docs/diagrams/03-replanning.svg)](docs/diagrams/03-replanning.svg) | [![专家独立评议与复议](docs/diagrams/04-debate.svg)](docs/diagrams/04-debate.svg) |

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
<summary>查看自由创作与实时语音的历史演示截图</summary>

这两张图来自早期版本，导航栏与当前工作台略有差异。

![自由创作的图文与配图](docs/images/05-creative-studio.png)

![实时语音客服与通话字幕](docs/images/06-rtc-subtitles.png)

</details>

## 网关与用量

工作台调用模型和外部应用调用工具各走自己的入口。预算按计划、独立任务或会话归集，分支不能重复使用同一份余额。

| 入口 | 负责什么 | 使用条件 |
| --- | --- | --- |
| [统一 LLM 网关](backend/app/services/llm_gateway.py) | 按角色切换推理强度。用 [PostgreSQL 行锁](backend/app/fusion/usage.py) 预留额度，释放锁后请求模型，按回执结算 | 主进程内执行，覆盖文本模型。图片、向量化和通话单独计费 |
| [只读知识 MCP](backend/app/fusion/knowledge_node.py) · 9115 | 返回片段编号与内容哈希。[主应用](backend/app/fusion/remote_knowledge.py) 核对用途、商品和快照后取原文 | 多客户端共享知识时启用，工作台可直接连接 |
| [HTTP → MCP 网关](backend/app/fusion/http_bridge.py) · 8115 | 面向普通 REST 客户端，只开放检索和本人 Wiki 任务的待审草稿 | 可选进程，需限定权限的工具令牌。维护和发布不经此入口 |

**一个预算例子**　计划还剩 1,000 Token，两项研究各申请 650。第一项预留成功后只剩 350，第二项被拦截。第一项实际使用 150，结算后可用额度回到 850。若回执缺失，保守保留占用，等待核对。

<details>
<summary>查看预留与结算流程，以及工作台拦截截图</summary>

![预览先合并同键请求，网关再执行预算检查和用量结算](docs/diagrams/06-budget.svg)

下面的隔离测试将预算设为 1 Token。页面显示待申请 17,992，实际拦截 1 次，已确认用量为 0。请求在发送前被拒绝，测试没有产生模型费用。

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

| 入口 | 工具 | 用途 |
| --- | --- | --- |
| `/mcp/knowledge/` | `search_knowledge` | 检索证据与快照 ID |
| `/mcp/operations/` | `search_knowledge`、`create_wiki_draft` | 为本人已有的 Wiki 任务生成待审草稿 |
| `/mcp/maintenance/` | `request_reindex`、`get_reindex_job` | 指定维护账号提交和查询索引任务 |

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

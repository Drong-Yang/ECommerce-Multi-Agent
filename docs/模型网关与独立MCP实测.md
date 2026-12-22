# 独立知识 MCP、HTTP 工具网关与模型预算

## 从工作台验证一次请求

本项目让运营人员把咨询转成带证据的 FAQ、Wiki 与文章。一次运营计划可能同时派出商品研究、规则研究和评议任务。这里主要解决两个问题，一是各分支怎样共用一笔预算，二是工作台和其他应用怎样查到同一版本的原文。

在项目根目录执行以下命令。本机需要已配置的 `backend/.env`、已建好的 Milvus 索引和 Docker Desktop。启动后进入[文字工作台](http://127.0.0.1:5185/)，使用已有账号登录。切换启动模式前先执行 `.\stop.cmd`。

```powershell
.\start.cmd -Live -WithVector -SkipVoice -WithGateway
```

1. **先演示拦截。** 在「运营协同」填写“为 SC-PB27 的重量问题整理一份 FAQ”，将「计划 Token 上限」设为 `1`，点击「生成协作计划」。打开「模型用量」查看被拦截的运营规划。预留需求大于余额时，请求在本机终止，实际用量为零。
2. **再演示正常规划。** 清空上限后重新预览，点击「查看模型用量」，核对推理强度、输入、输出、耗时和余额。真实模式下这一步可能扣费。预览后先停下，点击确认才会分派子任务。新计划有独立的追踪编号。
3. **最后演示外部调用。** 在同一目录运行下列命令，将 `demo` 改为工作台用户名。密码在提示时输入，脚本自动申请短期凭证，无需复制密钥。观察网关返回的请求编号、商品重量 568 克和引用。Milvus 检索可能产生向量化费用。

```powershell
.\backend\.venv\Scripts\python.exe scripts\mcp_client.py --username demo --bridge search "SC-PB27 多重？" --sku SC-PB27
```

日常只需独立知识服务时，使用 `.\start.cmd -Live -WithVector -SkipVoice -WithMcp`。省略这两个可选开关则仍走主应用本地检索。`.\stop.cmd` 关闭本项目应用进程，`.\stop.cmd -StopInfrastructure` 一并停止项目容器，保留数据卷。语音模式沿用原有端口和 RTC 配置。

## 请求如何流转

| 组件 | 文字模式下的入口 | 责任 |
| --- | --- | --- |
| 工作台与主 API | [5185](http://127.0.0.1:5185/) · [8015](http://127.0.0.1:8015/docs) | 登录、规划、审批、发布、任务执行、MCP 凭证和用量查询 |
| [统一 LLM 网关](../backend/app/services/llm_gateway.py) | 主应用内的 Python 模块 | 为原生 HTTP 与 LangChain 适配器统一选择文本模型、推理强度、输出上限，预留并结算用量 |
| [知识 MCP](../backend/app/fusion/knowledge_node.py) | [9115 健康检查](http://127.0.0.1:9115/health) | 独立进程。公开给已授权客户端的 `/mcp/knowledge/` 搜索当前快照，内部 `/mcp/retrieval/` 按任务快照检索 |
| [HTTP → MCP 网关](../backend/app/fusion/http_bridge.py) | [8115 接口说明](http://127.0.0.1:8115/docs) | 可选的独立进程，给没有 MCP SDK 的应用提供固定 REST 路由。现有工作台不依赖它 |

- 工作台的知识检索通过 [MCP 客户端](../backend/app/fusion/remote_knowledge.py) 直连 9115。内部凭证有效期 30 秒。服务返回快照、片段编号、内容哈希及检索信息，主应用校验用途、商品范围和哈希，再从相同快照取出原文。快照不一致或服务失联时拒绝采用该结果。已有的本地规则和已审条目仍可以独立回答相应问题。
- 原有 8015 上的 MCP 入口继续兼容。Wiki 草稿沿用主应用的任务归属检查与人工审核。索引重建留在维护入口。独立知识进程不启动任务调度器、不提供写入工具。此版本的只读限制在应用层，三个进程通过本机配置共享信任和数据库环境。
- REST 客户端先登录 `POST /api/v1/auth/login`，携带登录凭证到主应用 `POST /api/v1/mcp/token` 申请对应 scope，再将返回的 MCP 专用 Bearer 凭证交给 8115。有效期 15 分钟。直接拿登录凭证访问网关会收到 401。网关与上游分别校验权限。网关的 `X-Trace-ID` 用于区分 REST 请求，模型用量按业务计划或会话编号归集。

| 8115 接口 | MCP 权限与目标 | 允许的请求 |
| --- | --- | --- |
| `GET /api/v1/tools` | `knowledge` 或 `operations` | 只列当前权限可用的工具 |
| `POST /api/v1/tools/search_knowledge` | `knowledge` → 9115 | `{"query":"SC-PB27 多重？","sku":"SC-PB27"}` |
| `POST /api/v1/tools/create_wiki_draft` | `operations` → 8015 | `{"task_id":"已有任务编号","evidence_ids":["已有证据编号"]}`，只生成待审草稿，真实模式可能产生费用 |

网关不接收自定义上游地址、任意工具名或调用人编号。权限不匹配返回 403，参数或工具拒绝返回 422，上游不可用返回 502，超时返回 504。写请求超时后先核对任务，避免再次生成。所有入口均绑定本机回环地址。

## DeepSeek 分工

在 `backend/.env` 设置 `DEEPSEEK_API_KEY` 和 `DEEPSEEK_MODEL=deepseek-flash`。各岗位的实际策略可在「模型用量」页展开查看。具体字段参考 [DeepSeek 思考模式](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/)。

| 默认值 | 岗位 | 选择原因 |
| --- | --- | --- |
| `high` | 运营规划、内容规划、定向补查、商品／用户／运营／规则评议 | 综合目标、约束和证据，处理多方意见 |
| `low` | 商品与规则研究、知识补答、Wiki 草稿、语义质检 | 从资料中提取条件、检查引用与结构 |
| `off` | 追问分类、知识库流式答复、选题、写作、配图要点提取 | 缩短等待时间，将推理留给独立的规划和检查步骤 |

`DEEPSEEK_SUPERVISOR_EFFORT` 统一调整规划、补查和评议。`DEEPSEEK_REASONING_EFFORT` 调整知识补答。逐岗覆盖优先级最高，如 `FUSION_EFFORT_WIKI=low`，允许 `off/low/high/max`。调整后重启。`off` 会关闭思考。部分短任务的输出上限很小，应先验证再提高强度。

工作台文字流程没有自动切换到豆包的逻辑。原有的规则规划、资料不足提示及人工审核仍然有效。Embedding、图片和实时语音保留各自的服务配置，相关费用另计。

## 预算、费用与账本

![同键请求合并、并发预留与回执结算](diagrams/06-budget.svg)

[计量代码](../backend/app/fusion/usage.py) 使用 PostgreSQL 的 `fusion_llm_budgets` 与 `fusion_llm_calls`。以账号和追踪编号共同定位预算。计划预览、评议、派发、子任务及其后续生成共享计划额度。独立会话、独立任务及自由创作线程各有自己的额度。这里限制单次业务流程的 Token，用量不跨计划累计成账号月度配额。

1. `FUSION_TOKEN_BUDGET` 默认 120,000。计划可以单独调低，不能超过服务器上限。已保存的上限与当前服务器上限取较小值。
2. 先按所有消息正文的 UTF-8 字节数、每条 32 的开销、固定 128 和最大输出数估算预留量。事务锁定预算行，余额要扣除已占用量和正在调用的预留量。事务提交后才访问模型，网络等待期间不占用行锁。此估算偏保守，可能提前拦截，无法保证与供应商分词完全一致。
3. 获得完整用量回执后按输入加输出结算，多余预留释放。缓存命中是输入的子集。流式结果只结算一次，截断时仍记已发生的用量。超时或无有效回执时按原预留占用预算，标为用量未知，费用合计只含已确认部分。进程异常退出可能留下未结算预留，需要人工对账。
4. 估价按 `(命中输入 × 0.04 + 未命中输入 × 2 + 输出 × 8) / 1,000,000` 元计算。默认采用 [DeepSeek Flash 高峰单价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)，可通过 `FUSION_PRICE_HIT`、`FUSION_PRICE_MISS`、`FUSION_PRICE_OUTPUT` 调整。没有自动识别节假日和折扣时段，实际扣款以服务商账单为准。
5. `GET /api/v1/llm/usage` 返回当前账号最近 30 组有调用或拦截的记录。可加 `?trace_id=计划编号` 查询单组。用量表不记录提示词、回答正文、推理内容或 API 密钥。模拟生成不计费。已拦截的规划没有生成计划实体，直接从「模型用量」进入查看。

## 复现与实测范围

以下命令在项目根目录运行。先停止本项目应用进程，保留 Docker 环境。测试默认使用隔离库 `commerce_fusion_test`、本地样例资料和模拟模型，测试账号及记录不会出现在日常工作台。最后一项需要 Node 可加载 Playwright，并已安装 Edge。

```powershell
docker compose up -d --wait postgres
.\backend\.venv\Scripts\python.exe scripts\run_tests.py --output-dir .runtime\gateway-tests
.\backend\.venv\Scripts\python.exe scripts\check_gateways.py
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\check_usage_ui.ps1
```

| 本机验证 | 结果 |
| --- | --- |
| 真实 DeepSeek 合成样例 | 规划预览 513、选题 314、Wiki 草稿 948、流式写作 143，共 1,918 Token。四项合计估算 ¥0.008228。分别测试各环节，没有自动发布或拨打语音通话 |
| 并发与隔离 | PostgreSQL 同一预算 1,000，两个分支各申请 650，一个获准，一个拦截。回执为 150 后剩余 850。另一个账号无法查到这些明细 |
| 工具调用 | REST 和命令行均可查得 SC-PB27 重量 568 克。登录凭证误用、权限错配、额外参数被拒绝。模拟 FAQ 和 Wiki 均停在人工审核 |
| 前端与启动 | 1 Token 测试在调用前拦截，确认用量与占用均为零。浏览器验证桌面与 390 像素窄屏。另有 Vue 构建和 Windows 启停脚本测试 |

[查看 1 Token 预算拦截截图](images/13-token-budget.png)。需要单独复测真实规划时，给 `scripts\check_gateways.py` 加 `--live-preview`。它使用隔离库和合成需求，会触发一次付费规划。其余三个真实模型样例是本次开发中的单项验证。

## 当前限制与后续计划

HTTP 网关已在本机跑通，当前没有外部业务方依赖。等第二个应用接入后，再按接入方划分凭证、限流和审计。多实例部署还要补充分布式请求去重、独立只读数据库账号、服务间密钥隔离、异常预留对账和月度配额。目前同一幂等键的并发预览在单个主应用进程内合并。

# 架构与接口

## 选择与依据

采用 Python 标准库而非 AutoGen/LangGraph：本项目只有六个固定角色与明确阶段，自定义小型状态机可以直接验证每个信息边界和规则裁决，启动无需外部框架、数据库或前端构建链。多 Agent 由独立观察信息、角色提示与私有历史区分，不要求部署六份模型。

调研参考 [ChatArena](https://github.com/Farama-Foundation/ChatArena)：其环境/玩家/后端分层适合语言游戏，公开 pyproject 标注 MIT，发布页列出 v0.1.18，当前可见 5 个 Issue、2 个 PR。仓库精确最近提交时间、依赖兼容性与全部已知问题未能完整核实，因此不宣称其持续维护/无已知问题，也不引入其代码或依赖。本项目只参考分层思路，代码独立实现。上游入口：[发布记录](https://github.com/Farama-Foundation/ChatArena/releases)、[项目元数据](https://github.com/Farama-Foundation/ChatArena/blob/main/pyproject.toml)。

## 信息边界

跨局实验由 `learning.Experiment` 编排，详见 [实验设计](learning.md)。`MemoryAgent` 按座位分发自己的同角色经验，由 `Game.observation()` 加入 `private.long_term_memory`，这样审计保存的就是模型实际获得的记忆。原有单局不受影响。`RecordedAgent` 回放读取原审计中的记忆，不访问后来变化的个人档案。

个人档案独立原子写入；训练每局冻结输入，先完成真实对局，再逐人自省/写入记忆。以来源局ID幂等更新，避免中断造成重复学习。训练终点另存 `frozen.json`；前/后评测只读初始/训练终点快照。`.run.lock` 排除CLI与网页的重复写入，同局失败保留行动、使用量与自省断点。普通续局入口拒绝实验局，防止丢失记忆上下文。

新增HTTP入口：`GET /api/experiments`、`GET /api/experiments/{id}`（统计）、`GET /api/experiments/{id}/memories`（本机实验观察）；`POST /api/experiments` 创建并运行，`POST /api/experiments/{id}/resume|pause` 控制。`/lab` 为实验界面。实验记忆不属于公开游戏导出；实验室是本机操作者的查看入口，不向游戏AI共享。

`Game.state` 是唯一真实状态，只有主持程序持有。每个行动构造新的 `Game.observation(actor)`：

- `self`：自身身份与性格。
- `players`：公开座位、姓名、性格、存活状态，不含其他身份。
- `private.checks`：仅自身作为预言家的查验。
- `private.teammates/wolf_proposals`：仅狼人可获得；含当夜先前队友提案。
- `private.own_decisions`：仅自己的历史行动依据与怀疑度。
- `history`：仅公开事件，不含尚未结算的投票或其他私有信息。
- `action/legal_targets`：主持程序声明的当前行动与合法目标。

Agent 只接收信息副本，不接收 Game 对象；API 请求无共享会话。用户选择「主持人视角」只改变 UI 查询，不会改变 AI 的输入。提示词把玩家历史标记为不可信游戏数据，代码继续强制校验行动，即使模型受到其他玩家文字影响也不能改变规则或选择非法目标。

每个 `audit` 保存该次实际观察信息、行动和简短依据，便于核查；完整对局导出仅通过主持人视角获得。公开导出不含 snapshot、audits 或私有事件；终局身份属于公开信息，可正常展示。玩家导出包含该玩家有权获取的私有事件。

## 状态与失败语义

`night → discussion → vote → night/finished`；每次 `step()` 执行一个玩家决策。Agent 输出先校验，合法后才变更状态。投票在 `pending` 私有缓冲，全部提交后统一发布；平票进入一次复投。

HTTP 后台工作线程对状态副本执行模型调用，界面读取最后已完成的状态，避免模型响应期间阻塞 GET。成功后以原子文件替换保存，再将结果提交给会话。模型/API/保存失败则保留之前状态与行动队列，记录错误并停止自动运行；请求数与 tokens 统计可能包含失败调用，重试会再次消耗额度。暂停不撤销在途请求，当前行动完成后停止。

CLI 每行动保存；失败记录可用 `--resume` 继续。完整档案保留隐藏身份和私有输入，但无 API 凭据；本机文件以 0600 创建。历史回放从种子初始化，通过 `RecordedAgent` 逐一重放保存的行动，验证合法性；不会重新生成台词或调用模型。旧版本记录若不兼容当前规则则报错。

## HTTP 接口

服务仅监听回环地址，本机默认根路径模式无需密钥。JSON 接口错误以 `{ "error": "可读消息" }` 返回。

支持反向代理子路径：`serve --base-path /werewolf`（或 `WEREWOLF_BASE_PATH`）只接受带前缀的页面/API/静态资源并将 `/werewolf` 重定向到 `/werewolf/`；前端模块从 `import.meta.url` 推导基路径，HTML 使用相对静态资源，API/导航/下载/回放链接都自动带前缀，本地根路径模式保持兼容。写请求同时校验 `Sec-Fetch-Site`（拒绝 `cross-site` / `same-site`）与 `Origin`：允许显式配置的 `--allowed-origin` / `WEREWOLF_ALLOWED_ORIGINS`，或匹配本地反代传入的 `X-Forwarded-Host` + `X-Forwarded-Proto` / `Host`；不匹配或 `Origin: null` 返回 403。公网访问认证由反代层（如 Caddy Basic Auth）负责，后端不直接暴露端口。

| 方法/路径 | 输入 | 结果 |
|---|---|---|
| GET `/api/config` | — | 本机 Myai 配置是否可读、模型名；不检查余额，不返回密钥 |
| POST `/api/games` | `provider: demo/myai/openai/arena`, `seed`, `discussion_rounds: 1/2`, `strategy: standard/dramatic`, 可选 `human_seat: 1…6`（arena 不支持） | 201，公开初始状态；含真人座位时初始公开视图不泄露角色 |
| GET `/api/games/{id}` | `perspective: public/god/1…6` | 过滤视图与 busy/auto/error |
| POST `/api/games/{id}/action` | `action: step/run/pause` | 202，操作已接受；轮询 GET 查看完成结果；人类回合拒绝推进 |
| POST `/api/games/{id}/human` | 人类行动的合法 JSON 字段（与 AI 行动同 schema） | 202，校验并保存一次人类决定，不调用模型；非法或非人类回合 400 |
| GET `/api/games/{id}/export` | 同上视角 | JSON 下载；god 含可重放 snapshot |
| GET `/api/archives` | — | 本机与内置档案摘要 |
| GET `/api/archives/{id}` | `perspective`, `cursor: 决策数` | 在指定决策时刻重建的视图；进行中人类对局仅允许 `public` 或本人座位 |
| GET `/api/archives/{id}/export` | 同上 | 指定时刻/视角的导出 |

参数错误 400，跨站浏览器写操作 403，对局不存在 404，保存创建失败 500。其他静态路径按白名单提供，模型生成文字在网页中作为纯文本展示。


## v2 沉浸模式与生成配置

新游戏默认 schema_version=2、ruleset=immersive、双轮讨论。首轮顺序按 seed/day 轮换，第二轮反向，避免某座位永远收尾。speech 增加公开 claim/stance/question_to/question；claim 是自称身份，绝不作为真实角色写回 players。追问进入目标下次 observation.interaction，所有公开立场保留在可见历史中。memory 最多500字符，仅记录到私有 audit，并在本人下一次观察中提供；不会进入公共事件。

平票先转 defense，queue 仅为候选人，action 为 speak；全部辩护后回到 vote，所有存活者复投。首次投票已公开，候选人可以据此辩护；复投提交仍保持秘密。v1 档案仍按经典状态机回放，且不补写过去不存在的字段。

MiniMax 请求配置由 ProviderConfig.generation 统一生成，所有阶段 reasoning_effort=max，max_tokens=32768，对局行动超时300秒；复盘使用独立超时策略（见 v2.1 节）。v2 存储生成配置与每次安全调用元数据（参数、返回模型、usage、finish_reason、耗时），不存储 reasoning_content，也不存储鉴权头。前端显示实际等待时间与MAX标签。

新增 POST `/api/archives/{id}/resume`：从最后成功保存的 snapshot 恢复暂停会话，不执行模型请求；仅在用户点击推进后继续。已结束记录拒绝恢复。网页本地存储仅保存 id/source/perspective/cursor；刷新查找活动会话，服务重启则读取档案，用户可从档案继续。


## v2.1 智能体复盘

`review.py` 独立于对局状态机，只有完整已结束档案才能创建 `ReviewJob`。每局依次运行6个玩家反思任务和1个独立教练任务，同一模型使用不同提示与输入形成不同复盘角色。

个人包只包含自己的身份、本人历史审计与每次当时的 observation、公开及自身可见事件；教练包包含真实角色、完整事件、行动摘要与六份反思；发言以事件为准，不重复提供审计中的发言副本、私有memory或反思的调用元数据，避免重复上下文。教练事件会去掉 `audience`、默认 `claim: undisclosed` 等冗余字段，但保留全部事件编号并在打包后校验编号集合完整，避免压缩造成引用缺失。复盘默认玩家阶段600秒、独立教练1800秒；`WEREWOLF_REVIEW_PLAYER_TIMEOUT` / `WEREWOLF_COACH_TIMEOUT` 只调整传输等待时间，不改变 `reasoning_effort=max` 或 `max_tokens=32768`。`ReviewJob` 把实际策略写入 `review_policy` 元数据，旧复盘无该字段时按默认策略继续。游戏行动仍使用300秒。两类系统提示均把对局文本标记为不可信数据，要求避免事后全知偏差和未验证的必胜反事实。引用编号逐一验证是否属于该包的事件集合，结论本身仍属模型解读。

复盘以对局ID和snapshot的SHA-256关联，独立写入 `data/reviews/`，可读取 `examples/reviews/` 的已保存示例。ReviewManager以锁防止同局并发重复生成；每阶段成功后原子保存结果、生成参数与用量。失败不重复生成已成功的玩家；重启后把在途任务视为暂停，用户手动继续。查看完成缓存不加载模型密钥、不调用模型。复盘不回写Game，也不进入任何玩家后续决策。

| 方法/路径 | 用途 |
|---|---|
| GET `/api/archives/{id}/review` | 返回idle/运行进度/阶段结果/错误或完成缓存 |
| POST `/api/archives/{id}/review` | JSON `{provider: myai/openai/demo}`，后台启动或续跑；完成缓存直接复用 |
| GET `/api/archives/{id}/review/export` | 下载独立复盘JSON，含模型来源、用量及事件引用 |

网页只在终局加载复盘状态，不自动发起模型分析。用户选择真实模型开始复盘时，相应游戏输入会发送至所选供应商。新增测试使用离线基线和内存模拟。用户随后明确授权真实Myai验收：六名玩家已成功完成MAX自省；教练最初连续三次调用超时，保留6/7断点作为固定失败证据。2026-12-21 再次授权后从断点仅续跑独立教练，135.13秒完成并达到7/7；新结果保存在本机 `data/reviews/`，没有用离线结果替换真实教练输出。


## v2.3 网页前端

前端重写为无构建链的原生 ES 模块：`web/index.html`（大厅 + 对局室）、`web/lab.html`（学习实验室）、`web/common.js`（API 封装、自动转义的 `html` 模板、图标、顶栏与规则对话框）、`web/app.js`、`web/lab.js`、`web/style.css`（设计令牌 + 对局室）、`web/lab.css`、`web/theme.js`（首屏前设置明暗主题，避免闪烁）。

- 信息边界不变：前端只渲染 `/api` 已按视角过滤的数据；所有模型/玩家生成的文字经 `html` 模板转义后才进入 DOM，不拼接原始 HTML。
- CSP 保持 `default-src 'self'`（无内联脚本/样式、无外部字体与资源）；动态数值使用 `<progress>`、数据属性与 SVG 属性，牌桌座位位置由 CSS 三角函数计算，票型箭头的 SVG 视口按真实牌桌宽高比生成。
- 服务端静态资源改为显式白名单 `STATIC_ASSETS`（`/` 与 `/lab` 两个页面 + 列表内文件），其它路径一律 404；API 与路由未改变。
- 路由：`/` 对局室（`?archive=ID` 直接回放，`#archives` 打开档案），`/lab?experiment=ID` 实验室。本地存储仅保存主题与当前对局的 id/视角/进度。
- 对局室新增「局势脉搏」面板：用当前视角可见的 `audits[].suspicions` 绘制 SVG 怀疑度折线，并标记自称预言家、追问、立场变化、放逐票型、票型与发言倾向不一致、出局、PK/复投和终局等关键事件；标记点击后复用 `showEvidence` 跳到对应事件并高亮。公开视角不显示任何怀疑度（`game.view()` 已清空 audits），玩家视角只显示本人，全知视角可选择任一玩家。折线是玩家自报分数，不是客观概率；面板只使用已按视角过滤的接口数据，不新增私有导出字段，也不使用内联样式。

## v2.4 真人入座（一名真人与五个 AI）

`Game` 增加可选 `human_seat`（1–6 的整数；未设置时保持原六 AI 模式，电子斗蛐蛐/arena 拒绝）。`human_seat` 写入 `Game.state` 与完整档案 snapshot，随现有原子保存和重放机制持久化。

- **人类回合**：`Game.is_human_turn()` 判断当前行动者是否人类座位。轮到人类时，Session 的自动/单步命令不会调用 `agent.decide()`，自动对局在轮次边界暂停并记住是否从 `run` 进入（`auto_after_human`）；人类提交后按需自动续跑。`Game.step(decision, human=True)` 与 `Session.human_action()` 只在人类回合接受显式决定，经同一个 `validate_decision()` 校验（含沉浸模式 `speak` 字段与私有记忆非字符串拒绝），在副本上推进、原子保存成功后才替换当前状态；非法字段、非法目标、空白/超长发言或非本人回合均返回错误且不推进。人类审计记录 `source="human"`、`generation={"source":"human"}`，不调用模型也不伪造模型用量。
- **信息隔离**：`Game.observation(human_seat)` 仍只包含本人角色、本人查验/狼队友/队友当夜提案、公开历史与本人历史行动；前端行动面板只使用该 observation。`Game.view()` 仅在本人视角或 `god` 视角附带 `human` 结构，并且只在轮到人类时构造 observation；其他座位和公开视图不继承人类私有信息。`server.ensure_human_perspective()` 对进行中的人类对局拒绝 `god`、其他座位视角、`GET`/`POST` 导出和实时档案回放/复盘入口；服务端仅保留 `public` 与本人座位两个安全视角（公开视图本身不含身份、私有事件与私有审计），网页端在终局前隐藏视角切换并锁定为本人座位。终局后所有视角、导出与复盘解锁。
- **续局与回放**：每步（包括等待人类行动的空档）均已保存到原档案；刷新直接读取会话，服务重启后可由档案接口恢复或由网页「继续」重新建立 Session，下一人类行动继续写入。`storage.replay()` 通过 `RecordedAgent.consume_human()` 推进本人已保存决定，不调用模型；失败/异常 dump 保留原断点。网页大厅显示真人座位，档案与回放卡显示「真人 n 号入座」，人类对局导出中的 `human_seat` 与审计来源可离线核验。
- **前端**：大厅增加可选真人座位选择（arena 时禁用并清空）；对局室底部新增 `#human-panel`，按 `human.action` 渲染发言（沉浸模式的公开身份声明、投票倾向、点名追问、私有记忆）、夜间击杀、预言家查验或秘密投票表单；`buildHumanDecision()` 先做本地必填校验，再由服务端权威校验。对局状态显示「轮到你行动」，禁用「下一步/自动对局」；刷新、恢复缓存、键盘/座位点击均服从视角锁定。所有输出仍经自动转义 `html`，CSP 不放宽。
- **默认 Myai 五 AI**：`provider=myai` 时除人类座位外仍由 `LLMAgent` 使用 `ProviderConfig.load("myai")` 生成，保持 `minimax-code-global/MiniMax-M3.1-Flash`、`reasoning_effort=max`、`max_tokens=32768`、超时 `300s`；人类回合不会触发该 provider。

## 多模型竞技

- `POST /api/games` 支持 `provider=arena`，可带 `lineup` 数组，缺省使用仓库同名 JSON。CLI 支持 `--lineup`。每席一个独立 ChatProvider，配置文件只保存模型、供应商 ID、协议、座位和简称。2 号 micu-4 和 4 号 micu-claude 使用 [Messages 的 output_config.effort](https://platform.claude.com/docs/en/build-with-claude/effort)，其余席位（包括 Google Gemini）使用 chat 的 reasoning_effort。供应商报错只保留安全类别或 HTTP 状态码。用量按输入、输出、合计归一化，Messages 输入包含缓存创建和读取。
- 绑定置于 snapshot.lineup，不进入 players、history 或 observation。竞技模式还移除观察中的 seed。audit.event_id 指向对应行动事件。公开与玩家视图不传分席用量、失败记录和全知断点，防止通过夜间调用识别身份。
- CLI 与后台线程都用 storage.arena_step。文件锁保护每步，先核对磁盘快照，避免旧会话重复调用。发起请求前原子写入未确认标记。成功则原子替换为已裁决快照，失败则保留原队列、事件与审计，并在 snapshot.interruptions 追加安全记录。无法确认远端是否已处理的在途请求单独计数。终止进程无法保证远端恰好计费一次。成功提交的行动不会重发。
- stats.seats 从成功与失败记录合计。RecordedAgent 按游标重建历史统计，恢复时校验重放和绑定。网页按原文件路径继续 CLI 档案。只读 scripts/arena_report.py 校验完整重放后输出全知记录和选材摘要，不加载供应商配置。
- 两种协议都显式发送本项目的 User-Agent 和 Accept。HTTP 错误只对有限的已知错误码或字段做分类，不输出上游正文。请求使用紧凑 JSON。竞技模式的 interaction.public_stances 用 event_id 指向 history 原文，将同一段公开发言只发送一次。
- OpenCode Go 按[官方接口说明](https://opencode.ai/docs/go/#where-can-i-use-it)发送 x-opencode-session。标识按局 ID 和座位号生成，续跑时稳定，跨局、跨席隔离。它只用于路由和缓存，不传入玩家观察，不引用上一条模型回复。
- Micu 的 Claude 默认使用流式 Messages。显式配置流式 Chat Completions 时启用 stream_options.include_usage。按顺序合并可见的 content 分片，忽略 reasoning_content 等内部思考。收到有效结束原因后再做 JSON 和行动合法性校验，断流未完成不得提交行动。不会在失败后自动改用其他供应商。
- CLI 续局可显式指定 `--change-provider 座位号=供应商ID`。仅当前已确认失败且尚未调整的座位可变更，保留协议、模型、简称和推理参数。原阵容记在 snapshot.initial_lineup，手动变更边界记在 snapshot.provider_changes（行动序号、已发生中断数、原供应商和新供应商）。后续普通续局恢复当前阵容，重放按时间还原原有绑定，失败记录不会改写为新供应商。自动对局不会调用该功能。
- 若同一服务明确支持另一种传输协议，可在已失败的竞技席位上显式使用 `--change-protocol chat|anthropic`，协议也写入变更记录。micu-gemini 的 claude-opus-5-5 在线目录列有 anthropic 支持，选择 Messages 时沿用原配置的同一 /v1 地址。不会自动切换协议、模型或请求强度。
- Micu 的 Claude 外接按[请求头说明](https://docs.micuapi.ai/external-ua)使用 Messages 和指定的外接标识。原 micu-claude 及 micu-gemini 在 /v1 目录列出 claude-opus-5-5 时可显式选择 /v1/messages。两种协议均支持流式收集。
- 5 号默认使用 Magpie 的 Google Gemini 供应商（ID `google`）的 chat 地址和 `gemini-helium`。不访问本机登录账号。若旧阵容的配置协议与实际请求协议不同，变更记录用 previous_transport 和 transport 额外保留实际协议，历史审计按各自发生时的绑定校验。
- 旧阵容的 [Micu Gemini 分组](https://docs.micuapi.ai/gemini-cli)的 gemini-helium 使用单独安装的官方 Gemini CLI。可用 WEREWOLF_GEMINI_CLI 指定可执行文件。只使用隔离临时 HOME、虚拟本地鉴权和禁用工具的单轮配置；不会读写现有登录或把 Micu 密钥交给 CLI。后端只接收一次回环请求，校验固定模型、HIGH、8192、系统提示和用户观察，禁用目录树，CLI 的标准会话头仅含日期、系统和隔离临时目录路径，目的地址限制为 Micu，使用本机 Magpie 的 micu-gemini 配置。客户端准备失败不计入上游请求次数。额外命令行依赖只用于此模型，不影响其他模式或离线重放。

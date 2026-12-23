# 验证记录

## 基准环境与命令

基准日期：2026-11-06。Python 3.12，Conda 环境 `ai-werewolf`；浏览器测试使用 Chromium 与 Playwright。运行时仅依赖 Python 标准库。

```bash
python -m unittest discover -s tests -v
python -m compileall -q werewolf tests scripts
node --check web/app.js
node --check web/lab.js
python scripts/browser_smoke.py
```

## 已验证结果

| 范围 | 结果与边界 |
|---|---|
| 单元与集成 | 40项通过；规则、信息隔离、非法输出、夜间结算、秘密投票、PK、API错误、保存与续跑 |
| 离线整局 | 60组混合配置，加40组双轮沉浸配置；包括重复种子、不同配置，不是100个不同种子 |
| 回放兼容 | 经典、沉浸模式及固定样例可精确重建状态 |
| 浏览器 | 创建、逐步/自动/暂停、视角切换、投票、导出、回放、刷新恢复、档案续局及390px布局通过 |
| 复盘界面 | 离线七阶段、缓存重载、引用跳转、导出与手机布局通过；真实六份结果、错误状态与缓存展示亦通过 |
| 真实对局 | Myai / MiniMax M3.1 Flash MAX：29次调用、167027 tokens、两天后好人胜 |
| 真实复盘 | 六份 MAX 玩家反思成功；教练三次超时后保留6/7断点；2026-12-21 授权续跑教练完成7/7 |

真实复盘累计9次请求：6次成功、3次超时；已返回用量142383 tokens，超时请求未返回用量。六份结果的事件引用均在对应玩家可见范围，返回参数均记录 `reasoning_effort=max`。

2026-12-21 用户授权后，从内置 6/7 断点仅续跑独立教练：单次请求 135.13 秒返回，`finish_reason=stop`，教练阶段 22,026 tokens（prompt 8,139；completion 13,887，其中 reasoning 12,752），参数保持 `reasoning_effort=max`、`max_tokens=32768`、`timeout_seconds=1800`。任务状态 `completed`、`completed_steps=7/7`，累计 10 次请求、164,409 tokens、1,433.97 秒。六份玩家与教练内容均通过引用校验；教练引用 11 个事件编号（#12/#14/#16/#25/#28/#29/#30/#34/#37/#38/#43）均在 45 个事件内。新结果保存于本机 `data/reviews/255b768f0468.json`；固定样例 `examples/reviews/255b768f0468.json` 的 6/7 失败断点保持原样。离线 Chromium 只读检查确认界面显示 7/7、六份反思、一份教练与 11 个可跳转事件引用。

离线模式用于验证流程与界面，不代表大模型输出；单局胜负不能证明模型普遍能力。引用编号校验也不能证明模型解释的因果关系正确。

## 首次提交前复验（2026-11-06）

本节保留首次整理时实际执行的检查。后续版本的结果见下文；真实模型不会在仓库整理或普通测试中自动调用。

- 单元/集成：40项通过，耗时约9秒。
- Python / JavaScript语法：通过。
- 浏览器端到端：通过，两种规则整局、七阶段离线复盘、缓存、导出、引用跳转及390px布局，无浏览器错误、无外部模型请求。
- 暂存文件与凭据：38个文件检查通过，未发现已配置供应商密钥、私钥/令牌模式或秘密占位符；运行输出和本机配置被忽略，Markdown本地链接均可解析。

## v2.2 学习实验验收（2026-11-07）

- `ai-werewolf`环境中完整回归：53项测试通过，覆盖固定玩家/随机平衡角色、个人记忆与公开导出隔离、冻结评测、模型MAX参数、对局与自省失败续跑、实验互斥、快照校验、并发评测失败恢复及HTTP接口。
- `python scripts/browser_smoke.py`通过：经典与沉浸对局、原有7阶段离线复盘、18局离线学习流程、六份记忆查看、方法/个人统计、JSON下载、刷新缓存、实验对局回放与390px布局；无浏览器错误，无外部模型请求。
- 最终源码的53项回归在14.147秒内通过，Python编译、两份前端JS语法和Git diff空白检查通过；离线数据不作为学习能力证据。
- 用户授权的真实Myai MAX试验已完成：训练前6局、训练6局、训练后6局，另有24份个人训练自省。实验目录 `data/experiments/myai-max-learning-20261106/`，其中 `experiment.json` 为日程，`summary.json` 为统计，`verification.json` 为核验结果，完整对局在 `games/`，自省在 `reflections/`，个人记忆在 `players/`，每局实际输入在 `contexts/`，训练终点在 `frozen.json`。
- `python scripts/verify_learning.py data/experiments/myai-max-learning-20261106` 通过：18局、430次有效行动全部精确回放；24份自省引用合法；实际模型输入与本人当前角色记忆一致；只有训练局进入记忆，前后评测角色安排相同，评测未改变记忆；所有MiniMax行动和训练自省请求均为MAX。
- 共455次请求：430次有效行动、24次自省、1次切换并行评测时的中断请求。已返回token合计2,979,644；中断请求未返回token用量，不能将该数值当作完整计费量。API耗时累计12,220.16秒（并行请求耗时求和）。本轮对局/自省没有服务错误或模型非法输出。
- 前评测、训练、后评测的阵营结果分别为：狼人4/好人2、狼人3/好人3、狼人4/好人2。每阶段每人2次狼人、1次预言家、3次村民；每种方法由两名玩家组成，前后各12个玩家席次。

| 方法 | 前→后阵营胜率 | 前→后好人投狼率（正确票/有效票） | 前→后Brier误差（越低越好） |
|---|---|---|---|
| 经历检索 | 50.0% → 33.3% | 77.8%（7/9）→55.6%（5/9） | 0.208 → 0.279 |
| 反思规则 | 50.0% → 50.0% | 87.5%（7/8）→71.4%（5/7） | 0.218 → 0.282 |
| 经历＋反思 | 33.3% → 50.0% | 70.0%（7/10）→75.0%（6/8） | 0.217 → 0.260 |

混合组胜率与投狼比例上升，但三组Brier均增大，整体没有显示稳定提升。每方法只有两名不同性格玩家、每人仅六局评测，对手同时学习且模型有采样随机性，不能把变化当作算法有效性的因果或显著性证明。保持原始不利结果，没有通过换种子重跑筛选有利结果。

完成结果另做只读浏览器检查：18局、六份冻结记忆、MAX标记、导出、移动布局均正常；截图为 `docs/images/learning-lab.png` 与 `artifacts/19-real-learning-complete-desktop.png`、`artifacts/20-real-learning-complete-mobile.png`，不新增模型调用。课程报告与PPT仍未制作。

## v2.2 仓库整理与提交

提交范围为源码、测试、说明、选定截图与 [精简实验摘要](../examples/learning/README.md)。本机原始对局、日志、缓存和交付ZIP保持忽略；原有固定样例和失败证据保留。提交前核对摘要与本机完整证据一致，并检查暂存文件、凭据、Markdown链接和远端状态。实际提交与推送以Git记录及远端核验为准。

本轮复验：53项测试通过（13.968秒），规定的编译、两份JS语法、浏览器流程与Git diff检查通过；18局/430行动/24自省的离线核验通过。29个提交候选文件未发现已配置供应商密钥、GitHub令牌或私钥，Markdown本地链接有效，固定摘要与原始文件逐字节一致。此次整理未新增真实模型请求；已核对远端为 `Flagwill/werewolf` 的私有 `main` 分支。


## v2.3 前端重写复验（2026-11-09）

- `python -m unittest discover -s tests`：54项通过（含静态资源白名单与路径穿越 404 用例）。
- `compileall`、`node --check web/{app,common,lab,theme}.js`：通过。
- `scripts/browser_smoke.py`（Chromium，离线）：大厅与最近对局、规则对话框、经典/沉浸整局、公开/全知/玩家视角、票型箭头、导出过滤、回放与键盘、刷新恢复、档案续局、离线 AI 复盘与证据跳转、主题持久化、18局离线实验、390px 无横向溢出；无浏览器报错、无外部模型请求。
- 用真实 MAX 存档与真实学习实验做了只读视觉检查（暗色，1440px 与 390px）。
- 边界：只在 Chromium 验证，未测 Firefox/Safari；未在真实模型实时对局中跑新界面。

## v2.3.1 复盘超时修复、局势脉搏与失败归因（2026-12-21）

- 环境：`/home/flagw/.conda/envs/ai-werewolf/bin/python` 3.12.16；Chromium `/opt/google/chrome/chrome`。
- `python -m unittest discover -s tests -v`：64项通过（14.075秒）。新增覆盖教练包压缩后事件编号完整、`ReviewPolicy` 默认值/环境变量/非法值、玩家与教练超时及元数据、旧6/7断点仅续跑教练、真实 `examples/reviews/255b768f0468.json` 无模型调用加载、传输超时保留MAX参数，以及离线失败归因脚本的精确统计/只读/退化路径。
- `python -m compileall -q werewolf tests scripts`、`node --check web/app.js`、`node --check web/lab.js`、`node --check web/common.js`、`node --check web/theme.js`：通过。
- `python scripts/browser_smoke.py`：通过。新增断言覆盖局势面板：公开视角显示锁定提示且不渲染折线/玩家选择器，玩家3视角只显示本人数据，全知视角可选6名玩家，点击关键事件跳到「发言与事件」并高亮；桌面与390px截图无横向溢出，无浏览器错误，无外部模型请求。
- `python scripts/analyze_learning.py`：本机真实目录 `data/experiments/myai-max-learning-20261106/` 完整存在（18局、24份自省）。实际运行 `mode=full_experiment`、`games=18`；好人Brier 0.2144→0.2741，好人投狼率77.8%→66.7%；决策→事件映射完整、自省引用24/24、评测记忆冻结、记忆作用域和 `summary.json` 交叉复核均通过。脚本只读、零模型调用，输出到被忽略的 `artifacts/learning-analysis.{json,md}`。
- 真实教练7/7复跑（2026-12-21 用户授权）：从内置6/7断点仅续跑独立教练，135.13秒完成，状态completed、completed_steps=7/7；教练参数保持MAX/32768/1800秒，引用校验通过。新结果写入本机 `data/reviews/255b768f0468.json`；`examples/reviews/255b768f0468.json` 的旧6/7失败证据保持原样。离线只读浏览器检查确认完成态界面显示7/7、六份反思、教练与11个可跳转事件引用。
- 边界：局势折线是玩家自报怀疑度，不是校准概率；关键事件标记只做可见性过滤和事件定位，不推断隐藏身份。失败归因切片是描述性证据，不能证明记忆导致胜负变化。浏览器仅在Chromium验证。

## v2.3.2 子路径反代与 homelab 部署验收（2026-12-21）

- 本地回归：`python -m unittest discover -s tests -v` 共 66 项通过（原有 64 项 + 子路径兼容 + 反代同源/跨站校验）；`python -m compileall -q werewolf tests scripts` 通过；`node --check web/app.js && node --check web/lab.js && node --check web/common.js && node --check web/theme.js` 通过；`python scripts/browser_smoke.py` 通过（新增 `/werewolf/` 子路径静态资源、导航与 API 检查，无浏览器错误、无 404、无外部模型请求）。
- 服务器环境：`ali` Ubuntu / Python 3.12.3 / Caddy 2.11.4，已有 Caddy 站点配置 `/etc/caddy/Caddyfile`；部署前 `flagw.apay.eu.cc` 的 `/home` 返回 200、`/` 与 `/opencode` 返回 401、`/sentinel` 返回 502（既有状态）。`ali` 上未发现 Myai/OpenAI 可用凭据，`/werewolf/api/config` 返回 `myai_available: false`；保持离线演示与内置固定样例回放，不复制其他服务密钥。
- 部署配置：代码 `/opt/werewolf`（root 只读，运行用户 `werewolf`），数据 `/opt/werewolf/data`（`werewolf:werewolf` 0750），systemd `werewolf.service` 已 `enabled` 且 `active (running)`，仅监听 `127.0.0.1:8766`；Caddy 在 `/etc/caddy/Caddyfile` 中以 `@werewolf path /werewolf /werewolf/*` 反代并引入 `/etc/caddy/werewolf-auth.caddy`（`root:caddy` 0640，仅 bcrypt 哈希）执行 HTTP Basic Auth。已实测 SIGKILL 后 systemd 自动拉起（restart counter 1，新 PID `active (running)`）。
- 公网验收（Caddy Basic Auth 账号 `group`，密码仅保存在服务器哈希配置，不入库）：不带凭据访问 `/werewolf`、`/werewolf/`、`/werewolf/api/config` 均返回 `401` 且带 `WWW-Authenticate: Basic realm="restricted"`；带正确凭据访问 `/werewolf/`、`/werewolf/lab`、`/werewolf/api/config`、`/werewolf/api/archives` 以及 `theme.js`、`style.css`、`app.js`、`common.js`、`lab.js`、`lab.css`、`favicon.svg` 全部 `200`。POST `/werewolf/api/games` 创建离线演示对局返回 `201`，POST `/werewolf/api/games/{id}/action` 返回 `202`，随后 GET 对局确认 `decisions=1, busy=false, error=null`。带正确凭据但 `Origin: https://evil.example` 或 `Sec-Fetch-Site: cross-site` 的写请求均返回 `403`。Chromium 使用 Basic Auth 实测公网 `/werewolf/` 与 `/werewolf/lab` 的静态资源、GET/POST fetch、导航及 390px 窄屏布局，无浏览器错误或 ≥400 响应。
- 原有站点未受影响：部署后复查 `/home` 200、`/` 401、`/opencode` 401、`/sentinel` 502、`/api/config` 401，与部署前一致。

## 2026-12-21 · 电子斗蛐蛐第 1 局

### 终局与验收

- 本机档案 data/cs0502-arena-01.json，对局 ID 1317d5731a72，随机种子 3203387305。沉浸模式、双轮讨论、dramatic、high / 8192。
- Python 3.12.16 下 86 项测试通过，包括模拟协议、跨入口续局、失败用量、进程中断、非法投票、旧局回放和战报导出。compileall、app/lab/common/theme 四项 JS 语法检查及离线 Chromium 验收通过。浏览器覆盖多模型徽标、三份固定样例、390px 窄屏和子路径部署。测试不发送真实模型请求。
- 最终 18 个行动，27 个事件。首夜 6 号查出 2 号为狼并遇袭，白天 3 号以 4 比 1 被放逐，1、2 号狼人获胜。全局只有 1 局，没有赛后 AI 复盘。
- 共 33 次请求，631.56 秒。已报告输入 167,387、输出 44,120、总计 225,119 tokens。14 次旧失败缺少用量，Google 三次成功调用报告的总计比输入加输出多 13,612，按原字段保留。逐一验证 0–18 步离线回放，终局全知导出与原档案相等。实录覆盖全部事件原文、决策摘要和中断。真实档案额外离线浏览器检查了六个徽标、五条票型箭头、390px 布局。本机原件权限为 0600。经授权将[首局完整档案](../examples/cs0502-arena-01.json)、[实录与战报](../examples/arena/)和[终局截图](images/cs0502-arena-01-votes.png)作为固定样例纳入 Git。data/ 和 artifacts/ 仍保持忽略。

### 断点与恢复过程

| 行动 | 故障与处理 | 续跑结果 |
|---|---|---|
| 1–3 | 1 号两次 HTTP 403，补充客户端标识和 JSON Accept。2 号首次连接失败，具体原因未确认。6 号首次 HTTP 400，补充分席 OpenCode 会话头。 | 按断点依次完成两次狼人提名和预言家查验。 |
| 7 | 4 号 micu-claude 返回 503。经授权尝试同模型 micu-gemini 线路，Chat 和 Messages 均返回 500。 | 原线路上游更新后以 Messages 完成，保留绑定变更和失败记录。 |
| 8 | 5 号旧 Micu Gemini 线路经隔离 CLI 两次返回 403。经用户指定切换到 Magpie 的 google，模型仍为 gemini-helium。 | 保留前 7 步、11 个事件与 14 次中断。两轮发言和投票均成功，无需本机登录账号。 |
| 15 | 2 号 Grok 投票目标非法，消耗 8,882 tokens。未保存非法回复原文，具体类型无法确认。补充候选列表及 JSON 整数提示，保留严格校验。 | 经授权从第 15 步重发，成功投票。比对确认前 14 步、20 个事件与 15 次中断未变。 |

原始失败记录与每次手动换线均保存在本机全知档案，离线导出见 artifacts/cs0502-arena-01-transcript.md 和 artifacts/cs0502-arena-01-ppt.{md,json}。

## 2026-12-21 · 电子斗蛐蛐第 2 局

### 终局与验收

- 本机档案 `data/cs0502-arena-02.json`，对局 ID `fcb2e9f7537a`，随机种子 `3571737909`。沉浸模式、双轮讨论、`dramatic`、`high / 8192`。开局前离线选择新种子，使六席身份与首局全部不同且两名狼人不相邻；玩家输入不包含种子、全局角色映射、阵容或其他座位模型名称。
- Python 3.12.16 下 `python -m unittest discover -s tests -v` 共 86 项通过（18.380 秒）。`python -m compileall -q werewolf tests scripts`、四项 `node --check` 均通过。`python scripts/browser_smoke.py` 通过，覆盖多模型徽标、新增第 2 局样例、全部旧样例、390px 无横向溢出与 `/werewolf` 子路径；测试与浏览器验收均未调用真实模型。
- 最终 18 个行动、27 个事件。首夜 3、5 号狼人共同袭击 1 号，4 号预言家查验 2 号为好人。白天 3 号狼人悍跳预言家并给队友 5 号发金水，4 号真预言家立即对跳，5 号两轮配合施压。最终 4 号以 4–1 被放逐，狼人阵营获胜。1 号首夜出局，因此该席位没有行动请求；全局只进行这一轮追加对局，没有发起赛后 AI 复盘。
- 共 23 次请求、累计 440.00 秒。已报告输入 49,367、输出 32,188、合计 88,902 tokens；5 次失败未返回用量（1 次本地沙箱 DNS 阻断、4 次 `micu-4` 上游 HTTP 502），未确认完成 0 次。5 号 Google Gemini 的 4 次成功调用回报的总量比输入加输出多 7,347 tokens，按原字段保留，不重复加计。故障排查中的 Magpie 极小探测不计入本局 23 次请求，本地 usage 对成功探测记为 0 输入、0 输出。
- 逐游标 0–18 离线回放通过，终局全知状态与原档案精确一致；18 个行动全部为 `high / 8192`，实际传输协议、请求模型、返回模型、耗时与分席用量均已保存。只读审计确认玩家 observation 不含其他座位模型、供应商、简称或随机种子。
- 已执行凭据扫描：新增档案、实录、战报、文档和票型图均不含本机已配置供应商密钥、GitHub 令牌、私钥或 Bearer 凭据模式。固定发布件与 `artifacts/`、`data/` 原件一致，本机原件保持 0600，`data/` 与 `artifacts/` 仍被 Git 忽略。

### 断点与恢复过程

| 行动 | 故障与处理 | 续跑结果 |
|---|---|---|
| 1 | 沙箱内首次启动无法解析域名，请求未到达供应商，未消耗模型额度。 | 记录本地连接失败后，在安全联网进程从原断点续跑。 |
| 5 | 2 号 `micu-4 / grok-4.7` 连续 4 次返回 HTTP 502。经脱敏响应确认 Cloudflare `origin_bad_gateway`，且 Magpie 自带极小探测同样失败；空消息无效请求返回 400，排除鉴权与端点错误。等待上游恢复后，Magpie 探测成功。 | 保留前 4 个成功行动与 4 条无用量失败记录，从 2 号首轮发言原地续跑；未重发任何已提交行动，全部后续 14 步完成。 |

比赛过程与最终证据同步发布为[第 2 局完整档案](../examples/cs0502-arena-02.json)、[全过程实录](../examples/arena/cs0502-arena-02-transcript.md)、[PPT 战报](../examples/arena/cs0502-arena-02-ppt.md)、[战报数据](../examples/arena/cs0502-arena-02-ppt.json)和[终局票型图](images/cs0502-arena-02-votes.png)。

## v2.4 真人入座本地验收（2026-12-23）

- 环境：`/home/flagw/.conda/envs/ai-werewolf/bin/python`（Python 3.12）；统一使用离线演示与内存模拟，不发送真实模型请求。
- `python -m unittest discover -s tests -v`：98 项通过（26.968 秒）。新增 `tests/test_human.py` 12 项覆盖：真人座位参数/拒绝 arena、人类回合拒绝模型推进与非法行动零状态变更、沉浸模式发言字段与私有记忆类型校验、人类提前出局不阻塞、含人类整局精确回放与信息隔离、五个 AI 席位使用 Myai MAX/32768/300 秒且人类不调用模型、默认 Myai 配置读取不泄露密钥、HTTP 人类行动/视角/导出/复盘边界、非法 `human_seat` 与无人类座位拒绝、服务重启等待人类状态续局、重启恢复与新一轮完成。
- `python -m compileall -q werewolf tests scripts`、`node --check web/app.js`、`node --check web/lab.js`、`node --check web/common.js`、`node --check web/theme.js`：通过。
- `python scripts/browser_smoke.py`：PASS。新增离线真人 4 号沉浸模式整局：座位选择、真人徽标、视角锁定、非法 `god` 请求返回 400、开始自动后停在人类回合、刷新恢复、发言面板提交（claim/stance/question_to/question/memory）、私有记忆展示、本人导出不含 snapshot 且隐藏他人身份、390px 无横向溢出、终局解锁全知、全知导出包含 `human_seat` 与 `source=human` 审计、`replay(human_god).state == snapshot`、档案显示「真人 4 号入座」；原有 arena/历史样例/复盘/18 局学习/子路径流程全部通过，无浏览器错误、404 或外部模型请求。
- 真实实局随后由用户完成，见后两节；本节只记录本地离线与模拟验收。

## v2.4 部署验收（2026-12-23）

- 代码提交 `23ce2a4` 已推送至 `Flagwill/werewolf` 的 `main`；部署前备份 `/opt/werewolf/data` 到 `/var/backups/werewolf-data-20261223-160439.tar.gz`。`ali` 上 `/opt/werewolf` 从 `f6181d2` 快进到 `23ce2a4` 并重启 `werewolf.service`，服务 `active (running)`，仅监听 `127.0.0.1:8766`。
- 按[部署说明](deployment.md)在 `/var/lib/werewolf/.config/magpie/providers.json` 写入仅含 Myai 供应商的配置（目录 `0700`、文件 `0600`、属主 `werewolf:werewolf`），未改 systemd/Caddy；使用运行用户验证 `ProviderConfig.load("myai")` 为 `MiniMax-M3.1-Flash / 300s / max_tokens=32768 / reasoning_effort=max`，本机 `/werewolf/api/config` 返回 `myai_available: true` 与相同模型/参数。
- 从 `ali` 使用该配置访问 Myai 的 `/ai-pool/v1/models` 返回 HTTP 200 且模型列表中包含 `minimax-code-global/MiniMax-M3.1-Flash`（未发送聊天/计费请求）。公网无认证访问 `/werewolf/` 仍返回 `401`；回环静态资源包含 `human_seat` 与 `/human` 前端逻辑。
- 生产回环冒烟（使用 `Origin: https://flagw.apay.eu.cc`）：创建离线演示真人 6 号对局返回 `201`，公开视图不含任何 `role`；进行中 `perspective=god` 返回 `400`；启动自动后停在人类回合并返回合法行动；提交空人类行动 `{}` 返回 `400` 且后续 `audits` 数量未变。验证后删除该临时档案并重启服务清理会话，未改动其他对局。
- 后续：用户于同日通过公网页面完成一局「真人 + 五名默认 Myai AI」，档案、导出与回放核验见下节。

## v2.4 真实人类 + 五名 Myai AI 实局验收（2026-12-23）

- 用户通过公网 `https://flagw.apay.eu.cc/werewolf/` 页面实际完成对局 `6e886d3c03f6`（种子 42，经典规则，18 个行动，1 天，狼人胜）。人类入座 5 号，角色为狼人，提交 4 步（夜间提名袭击 1 号、两轮讨论发言、放逐投票 3 号）；其余五席共完成 14 步。档案 `provider=myai`、`model=minimax-code-global/MiniMax-M3.1-Flash`。
- 人类与模型边界：4 条人类审计均为 `source="human"`、`generation={"source":"human"}`，无模型用量；其 observation 的 `self.id` 均为 5，`players` 均不含角色，仅本人视角。14 条 AI 审计均记录 `parameters={"temperature":0.9,"max_tokens":32768,"reasoning_effort":"max"}`、`timeout_seconds=300`、`requested_model`/`served_model=minimax-code-global/MiniMax-M3.1-Flash`、`finish_reason=stop`。对局 `stats.requests=14` 正好等于 AI 行动数，累计 `tokens=43966`、`seconds=492.57`；人类回合没有模型调用。
- 保存与收录：完整档案已收录为固定样例 [examples/human-myai-6e886d3c03f6.json](../examples/human-myai-6e886d3c03f6.json)，与公网档案 `/opt/werewolf/data/6e886d3c03f6.json`（`werewolf:werewolf` 0600）及本机忽略目录副本 `data/human-myai-6e886d3c03f6.json` 的 SHA-256 一致（`668b3fc849075d4910f5bfa445adb29597faaed4e365d29ee8035d50eb7c2f26`）。生产回环导出的全知 JSON 与本机 `artifacts/human-myai-6e886d3c03f6-god.json`、本人视角 `artifacts/human-myai-6e886d3c03f6-own.json` 均为 0600；本人导出不含 `snapshot`、只有本人 4 条审计；全知导出与本机回放导出相等。
- 确定性回放：`storage.replay(archive).state == snapshot` 且 `replay(archive).export("god") == archive`；逐游标 1–17 重建通过。对真实谱系第 17 步的中间状态复核：进行中仅允许 `public` 与本人座位 5，拒绝 `god` 与其他座位；公开视图不含角色、审计或人类私有 observation。档案与导出扫描未命中本机 Myai 密钥、Bearer/API key 模式。
- 另：用户先前完成的 `50b5f16be9d1` 是真人 5 号 + 离线演示 8 步/21 步的沉浸模式完整对局，并生成离线规则复盘；它仅作为沉浸模式真人流程与界面证据保留（`/opt/werewolf/data/50b5f16be9d1.json`），不冒充真实模型对局。真实对局当前仅 1 局、1 个真人座位（狼人），未发起赛后将真实模型复盘；多真人联机仍不支持。

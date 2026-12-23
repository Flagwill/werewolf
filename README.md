# 雾隐 · AI 狼人杀

六个信息隔离的 AI 玩家，一个确定性游戏主持程序；也支持**一名真人入座**，其余五席由默认 Myai AI 控制。支持[六模型同台竞技](#电子斗蛐蛐)、单模型对局和离线演示。可在命令行或网页逐步推进、暂停续局，在网页切换视角、回放对局，也可在终局后按需启动 AI 复盘。

[架构说明](docs/architecture.md) · [开发记录](docs/development-log.md) · [验证记录](docs/validation.md) · [版本记录](CHANGELOG.md) · [样例说明](examples/README.md) · [Homelab 部署](docs/deployment.md)

新增「[固定玩家学习实验](docs/learning.md)」：网页导航进入 **学习实验室**（`/lab`），支持六名玩家的跨局独立记忆、三种学习方法、随机平衡身份、训练前后冻结评测、失败续跑和逐局回放。

![真实 MAX 对局回放界面](docs/images/game-room.png)

## 快速启动

基础应用仅依赖 Python 标准库。推荐使用独立 Conda 环境 **ai-werewolf**（Python 3.12）。首次克隆并启动：

```bash
git clone https://github.com/Flagwill/werewolf.git
cd werewolf
conda env create -f environment.yml
conda activate ai-werewolf
python -m werewolf serve --port 8765
```

打开 **http://127.0.0.1:8765**。也可以执行 `./run.sh`，脚本优先使用项目 Conda 环境。更换端口：`./run.sh --port 8766`。

### 子路径反代部署

公网或反向代理子路径无需改代码：后端加 `--base-path /werewolf`（或 `WEREWOLF_BASE_PATH=/werewolf`），反代保留路径前缀转发到本地回环端口；前端从模块 URL 自动推导基路径。写请求支持 `--allowed-origin https://你的域名`（可重复/逗号分隔，或 `WEREWOLF_ALLOWED_ORIGINS`），并兼容本地反代传递的 `X-Forwarded-Host` / `X-Forwarded-Proto`。完整 homelab 实例见 [docs/deployment.md](docs/deployment.md)。

已有源码和同名环境时可跳过克隆与创建环境两行。

## 体验顺序

1. 在大厅的「新建对局」选择驱动：**真实模型 · Myai**、**离线演示**（默认，无费用）、**电子斗蛐蛐** 或自定义 API；默认「沉浸模式」与两轮讨论，可设置种子和策略。可在「真人入座（可选）」选择 1–6 号中的一个座位亲自操作；其余五席由所选驱动控制（选择真实模型时即五个默认 Myai AI）。电子斗蛐蛐不支持真人入座。大厅右侧列出最近对局，未结束的对局可一键继续。
2. 点击「下一步」逐个观察行动，或点击「自动对局」。暂停会等待正在生成的当前行动完成。
3. 默认「公开」视角隐藏身份；点击牌桌座位或在侧栏选择玩家，切换到该玩家视角。「全知」可看到隐藏身份与私有行动，但 AI 玩家输入始终遵守信息隔离。含真人入座的实时对局会锁定为真人本人视角（仅含本人私有观察与公开记录）；终局后才开放全知复盘和其他视角。
4. 侧栏「投票」显示同时结算的投票，并在牌桌上画出所选一轮的票型箭头；「决策依据」显示当前视角有权查看的简短依据和玩家自报怀疑度（不是完整思考过程，也不是客观概率）。可按天筛选记录。对局室底部「局势脉搏」把当前视角可见的怀疑度画成时间折线，并标出预言家声称、追问、立场变化、票型与发言倾向不一致、出局和PK/复投等关键事件，点击可跳到对应事件；公开视角隐藏怀疑度，玩家视角仅显示本人，全知视角可选任一玩家。
5. 「对局档案」加载保存记录，可拖动决策进度回放，不消耗 API 额度。回放会重建当时的状态，公开视角不会提前揭晓终局身份。
6. 对局结束后，顶部出现「牌桌 / 复盘」切换。「复盘」页展示真相揭晓，并提供「AI 复盘室」：可选 Myai MAX、兼容 API 或离线规则演示，启动六名玩家自省和独立教练点评。首次生成通常需要7次模型请求；结果逐步保存、后续查看使用缓存，失败后继续未完成阶段。教练结论可点击事件编号跳回牌桌核对，支持单独导出。
7. 「导出记录」导出当前视角：公开/玩家导出已过滤；主持人导出包含身份、私有行动、实际输入与输出，可用于审查、回放或 CLI 续局。
8. 界面支持明暗主题（跟随系统，可手动切换）和手机宽度；快捷键：`N` 下一步、`P` 自动/暂停、`←` `→` 回放前后一步、`1`–`6` 玩家视角、`0` 公开、`G` 全知。

实时对局每完成一个行动即保存至 `data/`；内置样本位于 `examples/`。刷新网页会恢复当前对局。服务重启后可在「对局档案」点击「继续」，或从回放栏点击「继续对局」恢复最后成功的行动；回放时刻不会覆盖真实进度。也可使用下面的 CLI 命令。

## 真人入座（与五个 AI 同桌）

在大厅「真人入座（可选）」选择一个座位（1–6 号），再选择玩家驱动并开始对局。选择**真实模型**时，其余五席使用默认 Myai 供应商 `minimax-code-global/MiniMax-M3.1-Flash`，保持 `reasoning_effort=max`、`max_tokens=32768` 和对局行动超时 300 秒；人类座位不会发起任何模型请求。

- 轮到你时自动对局会暂停，牌桌下方显示「你的行动」面板，展示你的角色、私有查验/狼队友/短期记忆、公开追问与合法目标。面板覆盖发言（沉浸模式的公开身份声明、投票倾向、点名追问、私有记忆）、夜间击杀提名、预言家查验和秘密投票。
- 提交内容由主持程序按与 AI 相同的规则校验；空白/超长发言、非法目标、错误字段、非字符串私有记忆等会被拒绝且不推进状态。合法行动以 `source="human"`、`generation={"source":"human"}` 写入审计，你的理由、记忆和当次观察只对本人及主持人记录可见。
- 实时对局期间，服务端拒绝全知、其他座位视角、主持人导出和赛后复盘，避免通过换视角或导出偷看身份；仅允许公开视角与本人视角（前端锁定为本人视角）。终局后才完整揭晓并解锁复盘。
- 等待人类行动的状态会随每一步保存；刷新页面即可恢复，服务重启后从「对局档案」点击「继续」即可接着打。含人类行动的档案可确定性复放到最后一步，刷新/重启不会丢失历史。
- 真人导出仍是按视角过滤的 JSON，不含 snapshot；终局后的全知导出包含 `human_seat`、人类审计与可核验的完整 snapshot。单机模式只支持一名真人，不提供多人登录系统。

## 模型与配置

### 本机 Myai（已验证）

选择 `myai` 时，后端只读 `~/.config/magpie/providers.json` 中的 Myai 供应商，使用其 `chat` 地址和现有密钥，不修改 Magpie 配置，也不涉及账号注册或号池部署。

- 模型：`minimax-code-global/MiniMax-M3.1-Flash`
- 协议：OpenAI 兼容 `/chat/completions`
- 当前参数：temperature 0.9、max_tokens 32768、reasoning_effort **max**、对局行动超时 300 秒（复盘见下节）。所有新 MiniMax 请求（包括夜间、发言、投票）固定 MAX，不会自动降为 low。
- 每次行动独立发起请求，仅传该玩家当时合法可见的信息；不使用共享聊天会话。
- API 错误、空回答、非法目标/输出会显示错误并暂停，状态不推进，允许手动重试；不自动切换离线程序。

为 MAX 提供更大的输出预算，避免推理耗尽预算后没有最终回答。思考内容不展示、不保存为公开发言；记录安全的参数、耗时和 token 用量，网页显示等待秒数。MAX 可能增加等待和消耗，发言质量仍应结合实际记录判断。参见 [MiniMax 官方调用说明](https://platform.minimax.io/docs/guides/text-generation)。

可用环境变量：`WEREWOLF_MAGPIE_CONFIG` 指定配置文件路径；`WEREWOLF_MODEL` 指定模型；`WEREWOLF_REVIEW_PLAYER_TIMEOUT` / `WEREWOLF_COACH_TIMEOUT` 调整复盘玩家/教练的传输超时秒数（默认600/1800），不会降低 MAX。密钥只从已有本机配置或环境变量读入内存，不写入源码、网页和对局文件。

### 自定义 API / Ollama

选择 `openai`，通过以下环境变量配置：

| 变量 | 默认值 | 用途 |
|---|---|---|
| `WEREWOLF_BASE_URL` | `http://localhost:11434/v1` | OpenAI 兼容地址，包含 `/v1`，不含 `/chat/completions` |
| `WEREWOLF_MODEL` | `qwen3:8b` | 服务已有的模型名 |
| `WEREWOLF_API_KEY` | `ollama` | 从现有安全环境注入，勿写进代码或命令参数 |

兼容接口通过模拟响应测试；本机已实际验证 Myai。未部署/验证 Ollama，需自行准备能稳定输出 JSON 的模型。

### 离线演示

`demo` 是基于公开历史、身份和私有查验的确定性启发式 Agent。它可完成真实规则对局，用于无网演示和测试；**不是大模型输出，不应作为 AI 模型实验结论**。

## 电子斗蛐蛐

**CS0502 第 2 局真实对局 · 真假预言家对决** · [完整存档](examples/cs0502-arena-02.json) · [全过程实录](examples/arena/cs0502-arena-02-transcript.md) · [PPT 战报](examples/arena/cs0502-arena-02-ppt.md) · [战报 JSON](examples/arena/cs0502-arena-02-ppt.json) · [终局票型图](docs/images/cs0502-arena-02-votes.png)

**CS0502 第 1 局真实对局** · [完整存档](examples/cs0502-arena-01.json) · [全过程实录](examples/arena/cs0502-arena-01-transcript.md) · [PPT 战报](examples/arena/cs0502-arena-01-ppt.md) · [战报 JSON](examples/arena/cs0502-arena-01-ppt.json) · [终局票型图](docs/images/cs0502-arena-01-votes.png)

启动本地服务后，可打开[第二局回放](http://127.0.0.1:8765/?archive=fcb2e9f7537a)或[第一局回放](http://127.0.0.1:8765/?archive=1317d5731a72)，从开局逐步观看，无需模型凭据。存档和实录含全知视角的身份、私有观察和秘密投票。想保留悬念时，请先看公开视角回放。

在大厅选择「电子斗蛐蛐」可加载 [lineup.json](lineup.json)，默认选中沉浸、双轮、激烈交锋。入座只读取本机 Magpie 配置，推进才产生请求。六个座位按编号显示模型简称和颜色，发言、票型箭头、投票明细和局势脉搏沿用同一配色。网页默认仍为离线演示。

```bash
# 新局会产生费用，已有多模型档案禁止覆盖。可用 --provider arena 指定默认阵容
python -m werewolf play --lineup lineup.json --ruleset immersive --rounds 2 --strategy dramatic --seed 42 --output data/match.json
# 只继续已有档案，从最后成功行动的下一步开始，原地保存
python -m werewolf play --resume data/match.json
# 只读离线导出，断点或终局均可，输出到 artifacts/
python scripts/arena_report.py data/match.json
```

默认 5 号通过 Magpie 的 Google Gemini（ID `google`）调用 `gemini-helium`，使用其 OpenAI 兼容接口，不启动 Gemini CLI，不读取本机登录账号。旧档案保留原线路。若需更换当前失败座位的供应商，显式执行 `python -m werewolf play --resume data/match.json --change-provider 5=google`。此命令会直接续跑并产生费用。后续恢复只用 `--resume`。

阵容按 1–6 号依次提供 seat、provider（优先匹配唯一 ID）、model、label。protocol 默认为 chat，2、4 号通过 anthropic 接口调用，实际使用的传输协议在每步 generation.protocol 中记录。统一请求 high，输出上限 8192。各网关是否实际采用相同推理强度无法从成功响应推断。身份仍由种子洗牌，模型看不到绑定和种子。原 Myai 单模型模式保留 MAX。

Ctrl+C 或网页暂停等待当前行动完成。请求失败即停，检查原因后手动继续，不会自动重试、替换模型或发起复盘。断电等强制退出可能留下未确认请求，计为一次尝试，缺失的用量与耗时无法补算。CLI 档案放在 data/ 顶层即可从网页档案继续，历史回放游标不改变断点。

离线输出为 `match-transcript.md`、`match-ppt.md`、`match-ppt.json`。全知文件包含角色、私有理由和秘密票，仅供本机主持人查看和课后选材，分享前注意剧透。投票准确率统计投向敌对阵营的有效票占比，含复投。高光由身份声明、立场与投票差异、PK 等规则筛选，不调用模型。

## 命令行

```bash
# 无网络的完整对局
python -m werewolf play --provider demo --seed 42 --output data/demo.json

# 真实模型，鼓励身份博弈
python -m werewolf play --provider myai --seed 42 --rounds 2 --strategy dramatic --output data/live.json

# 经典规则（一轮讨论），MiniMax 仍使用 MAX
python -m werewolf play --provider myai --ruleset classic --rounds 1 --seed 42 --output data/classic.json

# 从最后成功行动继续，模型和供应商须与原记录一致
python -m werewolf play --provider myai --resume data/live.json --output data/live.json
```

种子只固定身份分配与离线策略；真实模型带采样，即使同一种子也不能保证相同发言或胜负。完整记录包含实际产生的行为，可确定性回放。

## 智能体赛后复盘

打开一场已结束对局（或将历史回放拖到终局），在「AI 复盘室」点击「开始 AI 复盘」。这会新发起模型请求，不是预先写好的终局摘要。

- 六名玩家分别收到自己的真实身份、实际行动、行动时可见输入以及可见事件；不会把其他玩家的私有记录混入其自我回顾。没有行动就出局的玩家须坦承记录不足。
- 独立教练收到完整角色、事件、行动摘要和六份玩家反思，分析关键转折、游戏内欺骗、合作和改进。提示词要求区分当时证据、赛后解释与未验证的替代策略。
- 每个关键判断必须引用输入中存在且有权查看的事件编号；编号校验能防止虚构引用，但不能保证模型的因果解释正确，仍应结合原始发言核对。
- 真实 Myai 复盘沿用 `max`，默认玩家阶段超时600秒、独立教练1800秒（对局行动仍为300秒）；仅放宽传输等待，不改变输出预算或推理强度。教练输入去掉重复字段但保留全部事件编号并校验完整。实际策略记录在复盘 JSON 的 `review_policy` 中；离线模式明确标注「规则演示 · 非模型」。对局与复盘的调用用量分别统计。
- 复盘保存至 `data/reviews/{game_id}.json`，不修改原对局。每完成一名玩家/教练就保存；刷新或重启后恢复已保存结果，失败后手动重试只生成未完成阶段。已完成结果复用缓存，不重复收费。
- 模型复盘会将该局游戏记录发送至所选模型供应商：玩家阶段发送本人可见输入和行动，教练阶段发送完整游戏事实与玩家反思。仅在用户点击开始时调用；查看档案不会自动发送。
- 回放尚未结束时隐藏复盘区，后台也拒绝对未完成对局生成复盘；在游戏决策中不会使用赛后结论。

命令行也支持复盘（输出路径存在时继续或使用已保存结果）：

```bash
python -m werewolf review --archive examples/demo-seed42.json --provider demo --output data/reviews/demo-review.json
# 真实模型：将 --provider 改为 myai，并选择要分析的完整对局档案
```

新增复盘功能通过自动化测试与浏览器验收。经用户授权，真实Myai MAX已完成六名玩家自省；独立教练在300/300/600秒下连续三次调用超时，留下6/7断点。随后将默认教练超时放宽到1800秒并压缩教练输入；2026-12-21 再次授权后从该断点仅续跑教练，135.13秒完成，真实复盘达到7/7（累计10次请求、164,409 tokens，参数保持MAX/32768）。新结果保存在本机 `data/reviews/255b768f0468.json`；固定样例 `examples/reviews/255b768f0468.json` 的6/7失败状态保留作历史证据，离线教练演示不能当作真实模型输出。

## 固定六个智能体：跨局学习

玩家姓名和性格固定，每局身份重新分配。每人独立保存自己的经历与策略，使用三种方法（每种两人，实验种子决定分组）：

- **经历检索**：保存本人实际行动、可见证据与胜负，按当前角色检索最近经历。
- **反思规则**：每局结束调用本人自省智能体，提炼带事件引用的教训和下次策略。
- **经历＋反思**：同时注入旧局片段和自省规则。

这是通过持久记忆进行的语言反馈学习，**没有修改模型权重**。旧局的座位、查验或队友不代表新局身份；每次只将本人的同角色经验注入自己的观察信息。反思是待检验的策略假设，不保证正确。

默认先评测6局、训练6局、再评测6局。前后使用相同身份安排，训练种子独立；每6局每人恰好2次狼人、1次预言家、3次村民。评测完全冻结记忆，评测结果不回流训练。界面展示各人/各方法的阵营胜率、角色分层样本、好人投狼率和怀疑度Brier误差，并提供原始结果下载。

```bash
# 离线验证18局完整流程，不作为真实学习结论
python -m werewolf experiment --provider demo --train 6 --evaluate 6 --output data/experiments/demo-learning

# 真实 Myai MAX：训练前6局 + 训练6局（含个人自省） + 训练后6局
python -m werewolf experiment --provider myai --train 6 --evaluate 6 --seed 20261106 --output data/experiments/myai-learning

# 失败/中断后从最后成功的行动或个人自省继续，不重复已完成调用
python -m werewolf experiment --output data/experiments/myai-learning --resume

# 只查看统计，不发起模型请求
python -m werewolf experiment --output data/experiments/myai-learning --status
```

也可在网页 `/lab` 创建、暂停、继续实验，查看六名玩家的个人记忆。暂停等待当前请求完成；CLI 使用 Ctrl+C。一次只能有一个进程执行同一实验。训练顺序执行，冻结评测默认最多并行两局（`--eval-workers 1` 可改为顺序）。CLI和网页创建的实验都保存在 `data/experiments/` 下；子目录包含 `experiment.json` 日程、`players/` 个人记忆、`contexts/` 每局冻结输入、`games/` 完整对局、`reflections/` 自省断点、`frozen.json` 训练终点和 `summary.json` 统计。对局可在档案回放；必须从实验入口续跑，以保留记忆。

六局评测和每方法两名不同性格玩家只适合探索：样本小、性格有混杂、对手也同时学习，不能归因为某种方法必然更强。系统不会预设提升，也不用所有玩家的胜率均值衡量“整体进步”。详细设计与真实运行状态见[实验说明](docs/learning.md)和[验证记录](docs/validation.md)。

本机已完成上述18局真实MAX试验和24份训练自省。混合组阵营胜率33.3%→50.0%，反思组50.0%→50.0%，经历组50.0%→33.3%；三组Brier误差均增大，没有显示稳定整体提升。仓库保留[固定实验摘要](examples/learning/README.md)，完整证据在本机输出与交付包中，可在学习实验室查看。对已完成实验可执行以下**离线证据核验**与失败归因分析，均不会调用模型：

```bash
python scripts/verify_learning.py data/experiments/myai-max-learning-20261106
python scripts/analyze_learning.py
```

`analyze_learning.py` 只读实验目录，默认优先完整真实实验（缺失时退化到固定摘要与离线演示），把 Brier 分解、方法/玩家/配对、记忆注入与命中、规则旧座位号风险及成功欺骗/票型识破/推理失误切片写入 `artifacts/learning-analysis.{json,md}`。真实18局运行结果：好人Brier 0.2144→0.2741，投狼率77.8%→66.7%，误差主要来自低估狼人；这些是描述性归因，不是因果证明。

![真实MAX学习实验，18局完成后的实际结果](docs/images/learning-lab.png)

## 简化规则

- 六人：2 狼人、1 预言家、3 村民。两阵营胜利；无女巫、守卫等额外角色。
- 夜晚：狼人依次提名非狼，后者看到队友提案；多数票选袭击目标，同票取座位较小者。预言家查验其他存活玩家的阵营。夜晚同时结算，当晚被杀的预言家仍完成查验。
- 沉浸模式（默认）：按种子和日期轮换首位，第一轮陈述、第二轮反向发言回应；可公开声明身份、给出投票倾向、点名追问。声明只是玩家说法，狼人可撒谎。每个玩家保存仅自己可见的简短记忆。
- 白天讨论后秘密投票，最后一票提交后统一公开，不能自投。沉浸模式最高票并列时，候选人先各辩护一次，再限定候选人复投；仍并列无人出局。经典模式按座位发言，平票直接复投。
- 终局复盘只在游戏结束后揭晓全部身份，展示实际追问、PK和自称预言家的片段；不提前向 AI 泄露真相。
- 狼人全灭，好人胜；存活狼人不少于好人，狼人胜；8 天上限后平局。出局不亮身份，终局统一揭晓。

## 代码结构

```text
werewolf/
  engine.py      主持程序、规则、状态机与可见性裁剪
  agents.py      角色提示词、六种性格、输出校验与离线基线
  provider.py    Myai / OpenAI 兼容 API，安全错误信息与调用统计
  review.py      六名玩家自省、教练点评、事件引用校验和复盘缓存
  learning.py    六人独立长期记忆、三种学习方法、训练与冻结评测流水线
  storage.py     原子保存、视角导出和确定性重放
  server.py      本地 HTTP API、后台运行与暂停
  __main__.py    网页和 CLI 入口
web/             无构建依赖的中文网页
tests/           规则、信息隔离、模型适配及 HTTP 集成测试
scripts/         可重复运行的 Chromium 浏览器验收与离线学习失败归因分析
examples/        可直接回放的对局样本
artifacts/       测试生成的界面截图（不纳入源码）
```

架构与接口见 [docs/architecture.md](docs/architecture.md)，验收条件见 [SPEC.md](SPEC.md)。仓库维护从 [AGENTS.md](AGENTS.md) 开始；开发历史、验证状态分别记录在 `docs/development-log.md` 与 `docs/validation.md`。这些是运行维护文档，不是课程报告。

## 测试

在 `ai-werewolf` 环境内：

```bash
python -m unittest discover -s tests -v
python -m compileall -q werewolf tests scripts
node --check web/app.js
node --check web/lab.js
node --check web/common.js
node --check web/theme.js
```

浏览器测试需要可选开发依赖，本机已装在项目环境中：

```bash
python -m pip install -r requirements-dev.txt
python scripts/browser_smoke.py
```

测试覆盖 60 组混合策略种子与额外 40 组沉浸模式双轮对局、PK辩护、私有记忆隔离、新旧回放兼容和重启后续局；另有真人座位专项测试覆盖非法行动不推进、人类回合不调用模型、Myai MAX 参数、整局混合对局回放、服务重启续局与 HTTP 视角/导出/复盘边界。浏览器脚本同时验证经典/沉浸整局、真人入座实时流程（视角锁定、刷新恢复、提交、导出、终局与回放）、刷新恢复、档案续局、复盘和窄屏。

脚本默认使用 `/opt/google/chrome/chrome`；可设 `WEREWOLF_BROWSER` 指向已有 Chromium。没有浏览器时可运行 `python -m playwright install chromium` 使用 Playwright 浏览器。浏览器测试只调用离线基线，不消耗真实模型额度，并写入 `artifacts/` 截图。

![六名玩家真实 MAX 复盘（历史6/7超时状态如实保留）](docs/images/player-review.png)

## 内置证据

- `examples/human-myai-6e886d3c03f6.json`：真人 5 号与五名默认 Myai（`minimax-code-global/MiniMax-M3.1-Flash`，MAX / 32768 / 300 秒）的经典规则双轮实局，种子 42。1 天 18 个行动后狼人胜；真人 4 步均记录为 `source="human"` 且无模型调用，AI 共 14 次调用、43,966 tokens、累计 492.57 秒。原档案通过确定性回放与视角/导出隔离核验。
- `examples/cs0502-arena-02.json`：六席真实对局，沉浸、双轮、dramatic、high / 8192，种子 3571737909。18 个行动、27 个事件；3 号狼人悍跳预言家给 5 号发金水，4 号真预言家对跳后被 4–1 放逐，狼人胜。共 23 次请求、已报告 88,902 tokens、累计 440.00 秒，其中 5 次失败缺少用量；未发起赛后 AI 复盘。
- `examples/reviews/255b768f0468.json`：对应MAX种子42对局的真实赛后复盘固定失败证据，六份玩家反思已完成并通过引用校验；教练三次超时、6/7待续跑。共9次请求（6次成功、3次超时），服务已返回的token用量为142,383；超时请求没有返回token用量。该状态与界面、导出一致。后续授权续跑成功的7/7结果保存在本机 `data/reviews/255b768f0468.json`（10次请求、164,409 tokens），不覆盖此固定样例。

- `examples/minimax-max-immersive-seed42.json`：v2 沉浸模式、双轮讨论、MAX 思考；29 次真实调用，167,027 tokens，模型总耗时约 470 秒，第二天好人获胜。首日查杀5号，夜间预言家遇袭，村民次日用票型识破2号；每步参数和用量见档案 `snapshot.audits[].generation`。
- `examples/minimax-seed7.json`：**v1 旧版 low 强度样本**，保留作兼容回放；真实 Myai / MiniMax M3.1 Flash，种子 7，激烈交锋策略；18 次 API 调用、29,996 tokens；首日平票复投后预言家出局，狼人胜。真实生成记录，非预写台词。
- `examples/demo-seed42.json`：离线启发式基线，21 次决策，好人胜。仅供流程演示与回放测试。

模型行为可能不合理；例如已验证的真实样本中，村民投出了真正的预言家。这是本次实际观察，不代表模型整体胜率或普遍规律。对局样本中私有理由是模型按提示输出的简短行动依据，不是对内部推理的还原。

本项目服务仅绑定 `127.0.0.1`，定位为单机课程演示；无账号系统（公网演示由反代层 Basic Auth 保护），当前只支持一名真人入座，不支持多真人联机、模型权重微调、报告或 PPT。

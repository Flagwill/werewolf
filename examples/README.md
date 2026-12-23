# 固定对局与复盘样例

这些文件包含虚构游戏角色、发言、私有游戏信息和模型行动摘要，无 API 凭据。完整档案供主持人视角核查与确定性回放，不能把全部身份表当作玩家在对局中可见的信息。

| 文件 | 来源 | 已完成状态 |
|---|---|---|
| [human-myai-6e886d3c03f6.json](human-myai-6e886d3c03f6.json) | 真人 5 号 + 五名默认 Myai 实局，经典规则、双轮讨论 | 18 次决策（真人 4 步、AI 14 步），1 天狼人胜；14 次 AI 调用、43,966 tokens，均 MAX / 32768 / 300 秒 |
| [cs0502-arena-02.json](cs0502-arena-02.json) | 六模型真实对局，high、双轮沉浸 | 18 次决策、27 个事件，真假预言家对跳后狼人胜。[实录](arena/cs0502-arena-02-transcript.md) · [战报](arena/cs0502-arena-02-ppt.md) · [战报数据](arena/cs0502-arena-02-ppt.json) · [终局票型图](../docs/images/cs0502-arena-02-votes.png) |
| [cs0502-arena-01.json](cs0502-arena-01.json) | 六模型真实对局，high、双轮沉浸 | 18 次决策、27 个事件，狼人胜。[实录](arena/cs0502-arena-01-transcript.md) · [战报](arena/cs0502-arena-01-ppt.md) · [战报数据](arena/cs0502-arena-01-ppt.json) · [终局截图](../docs/images/cs0502-arena-01-votes.png) |
| `demo-seed42.json` | v1离线启发式基线，非模型 | 21次决策，好人胜 |
| `minimax-seed7.json` | v1真实MiniMax，low | 18次调用，狼人胜 |
| `minimax-max-immersive-seed42.json` | v2真实MiniMax，MAX、双轮沉浸 | 29次调用，好人胜 |
| `reviews/255b768f0468.json` | MAX种子42对局的真实玩家复盘（固定失败断点证据） | 六份玩家成功，教练三次超时，6/7；后续授权续跑成功的7/7结果保存在本机 `data/reviews/`，不覆盖此样例 |
| `learning/` | 真实MAX跨局学习的固定统计与核验摘要 | 18局、430次有效行动、24份个人自省；完整原始对局保留在本机输出目录 |

`snapshot.audits[].observation` 保留行动时合法可见的输入；`generation` 只记录安全参数、模型名、用量与耗时，不包含密钥或完整内部思考过程。

从网页「对局档案」打开样例并拖到终局，可查看已有复盘。查看缓存不调用模型；手动继续真实复盘会消耗模型额度。请勿覆盖这些固定证据；新实验写入被忽略的 `data/`。

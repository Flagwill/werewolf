# AI 狼人杀仓库约定

本项目是独立的 Python 标准库应用，不是 AI 号池项目。不在本仓库修改账号池、注册账号或部署生产服务。

## 工作入口

- 使用与规则：[README.md](README.md)、[SPEC.md](SPEC.md)。
- 模块与信息边界：[docs/architecture.md](docs/architecture.md)。
- 历史与待办：[docs/development-log.md](docs/development-log.md)。
- 真实验证状态：[docs/validation.md](docs/validation.md)。
- 固定玩家学习与评测：[docs/learning.md](docs/learning.md)，入口 `werewolf/learning.py`、网页 `/lab`。
- 推荐环境：`conda activate ai-werewolf`，Python 3.12。

## 验证

```bash
python -m unittest discover -s tests -v
python -m compileall -q werewolf tests scripts
node --check web/app.js
node --check web/lab.js
python scripts/browser_smoke.py
```

浏览器验收使用显式离线模式，不消耗模型额度。真实模型测试有外部调用与费用，只在用户授权范围内执行；不得因超时自动切换模型或降低 MAX。

## 必须保持

- 主持程序裁决规则，模型不能自行改写角色、存活状态或投票结果。
- 玩家只接收自己的观察信息；公开导出不得带入私有审计。复盘仅在终局进行。
- `examples/` 是固定证据，不能将离线输出标成真实模型结果；修改规则后验证旧样例仍可回放。
- 对局和复盘分开保存。复盘失败保留已成功阶段，不能用模板冒充真实教练输出。
- 学习实验只给玩家本人的同角色旧经验；旧局身份不代表当前身份。训练/评测种子分离，评测冻结记忆，不能将评测对局用于更新个人档案。
- 凭据只从现有本机配置或环境读入内存，不进入 Git、命令参数、截图或日志。
- `data/`、`artifacts/`、`dist/` 为本机输出，保持忽略。需要长期展示的截图放 `docs/images/`，先检查不含凭据。
- 不改无关文件，不删除失败证据。记录代码修改、验证结果和未解决问题；提交和推送遵循当次用户授权。

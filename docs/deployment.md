# Homelab 部署（ali）

2026-12-21 将本项目作为课程小组公网演示部署到 homelab 服务器 `ali`。

## 访问信息

- 对局室：<https://flagw.apay.eu.cc/werewolf/>
- 学习实验室：<https://flagw.apay.eu.cc/werewolf/lab>
- 访问保护：Caddy 反向代理层的 HTTP Basic Auth（账号 `group`）。密码只以 bcrypt 哈希形式保存在服务器配置 `/etc/caddy/werewolf-auth.caddy`（`root:caddy`，`0640`），明文不写入 Git、日志或本文件。

## 部署拓扑

| 项目 | 位置 |
|---|---|
| 反向代理 | `/etc/caddy/Caddyfile`（站点 `https://flagw.apay.eu.cc`，`/werewolf`、`/werewolf/*` 受认证保护后反代到回环端口） |
| 认证片段 | `/etc/caddy/werewolf-auth.caddy` |
| 后端进程 | `systemd` 系统服务 `werewolf.service`，仅监听 `127.0.0.1:8766`，不直接暴露公网 |
| 代码目录 | `/opt/werewolf`（git checkout，代码由 `root` 持有；更新需要 root） |
| 数据目录 | `/opt/werewolf/data`（运行用户 `werewolf` 可写，对局/复盘/实验数据均被 `.gitignore` 忽略） |
| 运行用户 | `werewolf`（系统账号，无登录 shell） |
| 启动参数 | `--port 8766 --base-path /werewolf --allowed-origin https://flagw.apay.eu.cc` |
| 固定样例 | `/opt/werewolf/examples`（仓库内置的离线演示与历史样例回放，随代码更新） |

后端通过 `--base-path /werewolf`（或 `WEREWOLF_BASE_PATH`）识别子路径，并校验写请求的 `Origin`：支持显式允许的 Origin，也支持可信本地反代传递的 `X-Forwarded-Host` / `X-Forwarded-Proto` 或 `Host`；`Sec-Fetch-Site: cross-site` / `same-site` 以及不匹配的 `Origin` 仍返回 403。本地根路径开发方式不变：`python -m werewolf serve --port 8765`。

`ali` 上当前没有可用的 Myai/OpenAI 模型凭据，因此默认使用离线演示和仓库内置固定样例回放，不拷贝其他服务的密钥。

## 常用运维命令

在 `ali` 上执行：

```bash
# 查看服务状态
sudo systemctl status werewolf --no-pager

# 查看最近日志 / 实时日志
sudo journalctl -u werewolf -n 100 --no-pager
sudo journalctl -u werewolf -f

# 重启服务
sudo systemctl restart werewolf

# 检查监听端口（应仅见 127.0.0.1:8766）
ss -lntp | grep 8766

# 修改访问密码后重新加载配置（先校验）
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
```

更新代码（本地已将新提交推送到 `main` 后）：

```bash
sudo git -C /opt/werewolf pull --ff-only origin main
sudo systemctl restart werewolf
```

> `/opt/werewolf/data/` 下的运行数据被 `.gitignore` 忽略，`git pull` 不会覆盖；但更新前仍建议备份该目录。

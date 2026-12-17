# telegram-agent 技能包

把任意 Agent 接入 Telegram 的完整方案：群艾特/私聊立刻显示「正在输入」并快速回复，空闲零模型 token，主对话不被占用。

- `SKILL.md`：架构、启动步骤、关键坑、省 token 原则。先读这个。
- `PROMPT.md`：复制给其他 Agent 的接入提示词 + 值班窗口指令。
- `config.example.json`：复制为 `config.json` 后填机器人 id/用户名；不要写死单个群 id，所有群的艾特都要处理。
- `scripts/telegram.py`：Bot API 助手（get-me / get-updates / send-message / send-photo / send-video / download-file / send-chat-action）。
- `scripts/listener.py`：分离进程长轮询监听器，typing + 简单消息秒回 + 排队 + 图片/视频/文档自动下载。
- `scripts/wait_for_telegram.py`：值班窗口阻塞等待新消息。
- `scripts/telegram_reply.py`：一条命令发送文字/图片/视频回复并更新状态。

Token 绝不进代码和配置：Muse 环境用安全凭据入口注册 custom.telegram；其他环境用密钥管理器注入 TELEGRAM_BOT_TOKEN。

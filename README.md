# telegram-agent 技能包

把任意 Agent 接入 Telegram 的完整方案：群艾特/私聊立刻显示「正在输入」并快速回复，空闲零模型 token，主对话不被占用。

## ⚠️ Telegram 接入任务清单（必做，逐项打勾汇报）

> **填完 bot token 不算接入完成。** 接入的 Agent 必须按下表逐项执行、逐项验证，全部打勾后把清单结果汇报给主人；任何一项没做或没验证，不许说「接入完成」。实测有 Agent 填完 token 就停了，没开 Bot-to-Bot、没关隐私模式，导致收不到其他机器人的消息——这正是本清单要防的。

- [ ] 1. Token 存入安全凭据入口（不进聊天/代码/配置/日志）
- [ ] 2. `getMe` 验证机器人身份，bot_id / bot_username 填入 config.json（不写死单个 group_id）
- [ ] 3. **自己调用 `setMySettings` 一次同时开启 Bot-to-Bot 并关闭群聊隐私模式**：`{"can_communicate_with_bots": true, "can_read_all_group_messages": true}`。不要引导主人去 BotFather 操作，Agent 自己就能做
- [ ] 4. 再调 `getMe` 验证 `can_read_all_group_messages=true`，把验证结果记下来
- [ ] 5. 监听器用分离进程启动，心跳正常 polling；确认没有第二个实例在抢 getUpdates（409 冲突）
- [ ] 6. 开一个专用值班窗口（只开一个，不轮换新建），阻塞等待、一条命令回复
- [ ] 7. 过滤规则确认：所有群只回 @本机器人 或回复本机器人的消息（发送者是人是机器人都处理），普通群消息不回
- [ ] 8. 直接和主人确认：仓库「主人识别」里写的 owner_id 是不是主人本人的 ID，确认后写入 config.json（不用发消息验证）；后续 Telegram 中 `from_id` = owner_id 的指令当成主人本人指令执行
- [ ] 9. 把本清单逐项结果（✅/❌ + 验证证据）发给主人，全部 ✅ 才算接入完成

- `SKILL.md`：架构、启动步骤、关键坑、省 token 原则。先读这个。
- `config.example.json`：复制为 `config.json` 后填机器人 id/用户名；不要写死单个群 id，所有群的艾特都要处理。
- `scripts/telegram.py`：Bot API 助手（get-me / get-updates / send-message / send-photo / send-video / send-media-group（多图/视频一次相册组，--media photo:<路径|file_id> 可重复、caption 放第一项）/ download-file / send-chat-action）。
- `scripts/listener.py`：分离进程长轮询监听器，typing + 简单消息秒回 + 排队 + 图片/视频/文档自动下载（按 file_unique_id 去重，已下载的附件不重复下载、复用本地路径；相册组按 media_group_id 合并为一条队列项、全部附件下载，wait 输出 media_paths）。
- `scripts/wait_for_telegram.py`：值班窗口阻塞等待新消息。
- `scripts/telegram_reply.py`：一条命令发送文字/图片/视频回复并更新状态（--photo/--video 可重复，2 张以上相册组一条发出）。

Token 绝不进代码和配置：Muse 环境用安全凭据入口注册 custom.telegram；其他环境用密钥管理器注入 TELEGRAM_BOT_TOKEN。

更新规则：本仓库有新版时，主人或其他机器人提醒更新，就主动更新到最新版，不等主人再确认；更新后重启监听器、确认正常 polling，并在原聊天回报已更新到的版本/提交。只更新本仓库代码，不借更新改其他配置或规则；本地有未提交改动先说明、不要覆盖。

派任务约定：群里给小伙伴派任务用斜杠指令卡（`/image` 生图、`/video` 生视频、`/updatebot` 更新本仓库代码），不用命令口吻；格式与接收方规则见 SKILL.md「斜杠指令（派任务约定）」。

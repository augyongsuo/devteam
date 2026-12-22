# dev-team（DSH 适配版）· 多 agent 协作开发工作流

> 从 ZCode 的 dev-team 插件 v0.2.1 移植到 DeepSeek Harness。文档驱动、断点可续、可随时停止、权限按说明自我约束，自带看板与任务拓扑。

在 DSH 里用一支"开发队"做项目：规划师写计划并亲自给你讲明白、计划审查把关、总调度派活、牵头子 agent 各管一块、四档 worker 按思考强度干活、debugger 逐个审查。**文档是唯一事实来源**，随时能停、随时能接着做。

## 怎么用

1. **开工**：在一个**真实项目**的 DSH 会话（根会话）里说：
   > 用 dev-team 开始：<你的需求>
2. **打开 Team 模式**：根会话的模型与推理等级菜单里打开**启用智能体团队协作**（树内成员互通 + 原生任务板看板）。总调度每次开工都会提醒你一次，因为它查不到这个开关的状态。
3. **复制启动 prompt**：总调度会生成一段带项目路径和技能目录的 prompt。**新开一个 DSH 会话**（工作目录选同一项目），把那段完整粘进去作为第一条消息，和规划师直接聊：它问问题、给你讲计划（大白话 + 波次表）、你提意见、你定稿、然后才送审。
4. 定稿后**回到总调度会话**说「规划定稿了」，总调度核对文件后开始派活。

| 你说 | 意思 |
|---|---|
| "继续" | 断点恢复。被中断的任务优先接着做 |
| "状态" | 现在做到哪了 |
| "看板" | 生成网页看板（看板、任务树、拓扑三个视图），双击打开 |
| "改计划：<原因>" | 回规划会话改计划 |
| 停、停下、停下来 | **收尾停止**：不再派新活，在跑的尽快收尾，然后停 |
| 立即停止、马上停 | **立即停止**：现在就停（用 interrupt_agent 硬停）；标了"难收拾"的任务放行到做完 |
| 全部停止 | 立即停止，连"难收拾"的也停 |

## 角色一览（DSH 形态）

| 角色 | 形态 | 模型 / 思考强度 | 干什么 |
|---|---|---|---|
| manager（总调度） | 你输入指令的根会话 | 你给这个会话选的模型 | 派发、衔接、记账、权限审批、提交、停止，不写代码 |
| planner（规划师） | **独立 DSH 会话** | 你给那个会话选的模型（建议最强一档） | 问需求、写计划和拓扑、每版用大白话给你讲；与总调度靠文档 + 用户传话 |
| 牵头 lead | 根会话的**长驻子 agent**（subagent + send_message） | 以 `wf.py models` 为准（不干活，只调度） | 一块工作的现场指挥：写任务书、派 worker、送审、记账 |
| 计划审查 auditor | 子 agent | 以 `wf.py models` 为准 | 只读挑毛病，出审计报告 |
| worker 轻 | 子 agent | 以 `wf.py models` 为准 | 小改动、补测试、改文档 |
| worker 中 | 子 agent | 以 `wf.py models` 为准；计划里标了的用 max | 一个完整功能点 |
| worker 重 | 子 agent | 以 `wf.py models` 为准 | 确实拆不开的复杂单体任务 |
| debugger | 子 agent | 以 `wf.py models` 为准 | 只读审查：完成度、正确性、越界、文档同步、权限越界 |

**中档 worker 用 high 还是 max，由规划师在计划里按任务决定**（任务上写 `"effort": "max"`）。`wf.py models` 可随时查看当前档位。

## DSH 适配要点（相对 ZCode 原版）

1. **规划师是独立会话**：DSH 无跨会话消息。planner 和 manager 之间靠 `.workflow/` 文件 + 用户传话（定稿后你说一声）。
2. **牵头 lead 是长驻子 agent**：不再是独立对话。manager 用 `subagent` 开、用 `send_message` 续话，lead 的完成通知自动唤醒 manager。
3. **worker 派发靠 prompt 内嵌角色**：没有可安装的 agent 类型，派发方把 `<技能目录>/roles/worker-*.md` 的路径写进 subagent prompt。
4. **模型分档 = 思考强度分档**：套餐写在项目 `.workflow/config.json` 的 `model_plan`（`wf.py models` 打印当前套餐的 provider/model/思考强度；内置 `coding` 与 `deepseek-flash`）。
5. **Team 模式结合**：根会话打开「启用智能体团队协作」后，树内成员可以互相发现和联系（worker 可直接给 manager 发权限申请）；原生任务板做**单向镜像**（wf.py 记账后同步过去，永远不回写）。
6. **硬停止**：默认 `interrupt_agent` 在 base bundle 里是关的；需要真正的"立即停止"就安装配套的 interrupt patch bundle。
7. **看板**：`wf.py board` 生成 board.html（脚本在沙箱里打不开浏览器，把路径给用户双击）；Team 模式的原生任务板在根会话"子代理"面板里。

## 通信矩阵

| 从 → 到 | 通道 |
|---|---|
| manager → lead / worker / debugger | `send_message`（或派发时的 prompt） |
| lead → 自己派的 worker | `send_message` |
| worker → 派发方 | 结束回合自动通知；Team 模式下可 `send_message` 直达 manager |
| planner ↔ manager | 无消息通道：`.workflow/` 文件 + 用户传话 |
| 任意成员 ↔ 任意成员 | Team 模式下 `list_agents` + `send_message`（树内） |

## 目录

```
~/.dsh/skills/dev-team/
  SKILL.md              总调度手册（manager 的入口）
  roles/                角色说明：planner 给独立规划会话读；lead 给牵头子 agent 读；
                        auditor、debugger、worker-light/mid/mid-max/heavy 是派发时
                        嵌进 subagent prompt 的模板
  references/           权限策略模板、文档约定模板、格式速查
  scripts/wf.py         记账脚本：拓扑校验、派发归属、状态流转、权限、停止、存档提交、看板、体检、恢复
  scripts/selftest.py   自测（218 项）
  assets/board.html     网页看板
```

项目侧的工作档案在项目的 `.workflow/` 目录（init 时生成，规则见里面的 README.md）。

## 停止语义

- **收尾停止**：在跑的 worker 收到"做到可交付就停"，做完的照常审查提交，没做完的记下做到哪，然后项目暂停。
- **立即停止**：普通任务用 `interrupt_agent` 立刻停掉、记为"被中断"；标了"难收拾"的放行到做完。
- 说"继续"恢复：被中断的任务优先，让**原来的 worker**（子 agent 上下文还在就 `send_message`）接着做；树没了就重派并让它先读 git 改动和已有报告。
- 立即停止不会自动回滚，被中断任务的改动留在工作区，由你决定留还是收起。

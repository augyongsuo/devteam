---
name: dev-team
description: 用户点名 devteam、dev-team 或 $dev-team 时使用。支持多代理开发、规划与审计、任务分派、代码复审、状态、看板、停止和断点继续。
---

# Codex 开发团队

当前对话负责调度。以项目 .workflow/ 为准。在项目根目录用 Python 3.12 执行 python "<本技能目录>/scripts/wf.py" 后接以下参数。路径含空格时加引号。缺少 CODEX_THREAD_ID 时为当前会话设置唯一且稳定的 DEV_TEAM_SESSION_ID。不要将技能目录作为项目根。

## 调度
- 状态执行 status，看板执行 board 并返回本地链接。仅查询时不初始化或派工。
- 开始执行 check，首次执行 init --request "用户需求"。已有档案走继续流程。执行 session-register --role manager 和 inbox。新项目默认开启 Git 自动提交（commit 为 auto），小步骤通过后自动提交。勿覆盖已有用户配置。
- 首次规划和改计划按下方独立会话流程执行。
- 执行 next，按结果给大步骤指派 roles/lead.md，叶任务先 perms 编号，按模板写 .workflow/tasks/编号-brief.md，照录权限，再 start 编号。按返回的 dev-team-worker-* 选择 roles/worker-*.md。派发后用 agent 编号 实际代理ID 登记。只并行处理互不冲突的任务，受当前可用槽位限制。
- wait_agent 等待交付，读取报告，完成后 submit 编号，交给独立的 roles/debugger.md 复审。通过后按需更新文档再 pass 编号，驳回则 reject 编号、start 编号并用 followup_task 发回原代理。遇到权限请求先核对用户授权和沙箱限制。不得自行扩大权限。
- 继续时读 status、inbox、next 和现有报告，核实代理仍在线再续派，避免重复执行。停、立即停止、全部停止按原手册第 11、12 节记账并停止新派发，立即停止时用 interrupt_agent 中断对应代理。验收按第 8 节办理。

## 平台约定
所有代理都要收到本节约定。角色文件只取正文，忽略 ZCode 模型和工具元数据。继承当前权限。按下列 Codex 配置派发。仅后台子代理用 spawn_agent，Planner 由 Manager 用 create_thread 创建，消息用 send_message，空闲代理用 followup_task。无嵌套派发能力时由总调度代派。每个角色运行脚本前使用自己的 DEV_TEAM_SESSION_ID，禁止共用父会话身份。无法派发时明确报告限制，不虚构独立审查。
references/zcode-manual.md 仅供查阅工作流细节。本节优先。跳过 setup、重命名、套餐配置、日志监听、watchers 和后台唤醒。使用当前回合的代理通知和显式继续。不得承诺额度恢复后自动运行。

## 模型与推理强度
每次调度先运行 wf.py models。Manager 是主对话，目标为 gpt-6.3-astra low，遵循当前会话实际设置。除独立 Planner 会话外，所有子代理调用 spawn_agent 时显式传 fork_turns="none"、model 和 reasoning_effort，使用 models 对应行（去掉 dev-team- 前缀）。给出独立完整的任务上下文、技能路径、角色和本节规则。若不可用，说明限制，不静默换模型。所有旧手册和角色中的模型建议以此配置为准。
仅当用户明确指定某任务用 worker-max 时，执行 start 编号 --worker-max，派新的 worker-max，不能复用其他模型的代理。普通 start 恢复常规分级。中档 effort=max 仍为 worker-mid-max。以 start 实际返回的角色、model 和 reasoning_effort 为准。

## Planner 独立会话（优先于通用派发规则）
- 只有 Manager 负责建立规划会话。用户要求独立规划会话时，首次规划先用 wf.py session-list 核对登记，已有同一项目的有效 Planner 就复用。改计划也回原规划会话。禁止把 Planner 派为 spawn_agent 或让 Manager 代传规划问答。
- Manager 调用 mcp__codex_app__create_thread，在侧栏创建可见对话，title 为 规划｜项目名，model 为 gpt-6.3-astra，thinking 为 low。同项目使用现有 projectId 和 local 环境，不新建工作树。无项目则使用 projectless，明确提供原项目绝对路径。遵循工具授权要求，如缺少明确的新建会话授权，先取得授权。
- prompt 写明：你就是独立 Planner，直接与用户讨论，不再创建规划会话。读取指定技能目录的 SKILL.md 和 roles/planner.md，切到指定项目根目录，使用自己的 CODEX_THREAD_ID 登记 planner，读取 .workflow/requirements.md，直接向用户开始规划。提供项目根、技能目录绝对路径和 Manager 编号。不得复制 Manager 会话身份。
- Manager 将新会话链接或标题交给用户，核对登记后等候规划完成。创建失败时说明原因，允许用户在同一项目新会话输入 $dev-team 规划。收到该指令直接进入 Planner 角色。Planner 与用户定稿后才派 auditor，审计通过并导入后写入 Manager 收件箱。Manager 继续时用 inbox、status、next 确认计划已经导入，再派开发任务。

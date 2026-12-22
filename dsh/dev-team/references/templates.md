# 文档格式速查（给 manager 与牵头对话）

worker 和 debugger 的完整格式在各自角色文件里；这里是派发方核对用的摘要。

## 任务书 `tasks/{编号}-brief.md`（派发方写）

先运行 `wf.py perms {编号}`，它会给出目标、验收标准、涉及范围，以及「权限」一节要照抄的几行。

```markdown
# T03 标题

## 目标
（小步骤的 goal 展开成 worker 能独立执行的说法）

## 验收标准
1. （可检验：能跑的命令、能对的输出、能看的文件）
2. …

## 涉及范围
- src/xxx.py、tests/test_xxx.py（touches 原样）

## 权限
（原样照抄 `wf.py perms` 输出的那几行，包括最后一句兜底规矩）

## 要读的文档
- .workflow/ARCHITECTURE.md 的「计费」一节（如相关）

## 注意事项
- 依赖的产出：T02 的交付在 …
- 这个任务是父任务 T02 的子任务：父任务的总目标是 …
- （风格约定、不要动什么）
- 上次被中断过：先看 git 改动和已有报告，从那里接着做，别重做
```

运行中批准了新的权限，要把它加进「权限」一节——文档是契约。

## 派发短信息（给 worker）

> 项目目录：`<绝对路径>`。读 `.workflow/tasks/T03-brief.md` 按它做，权限一节是你的范围。完成后把报告写到 `.workflow/tasks/T03-report.md`（格式见你的角色说明）。

派完立刻记下 worker 的编号：`wf.py agent T03 <agentId>`。

## 审查派发短信息（给 debugger）

> 项目目录：`<绝对路径>`。审查小步骤 T03（第 1 轮）：任务书 `.workflow/tasks/T03-brief.md`，worker 报告 `.workflow/tasks/T03-report.md`。把审查报告写到 `.workflow/tasks/T03-review-r1.md`。

## 交付报告 JSON（worker 写，`wf.py submit` 校验）

```json wf-report
{ "task": "T03", "status": "done",
  "changed_files": ["…"],
  "structure_changed": false, "doc_impact": "none",
  "permissions_used": [{"category": "network", "value": "install", "what": "用 pip 装了 requests"}],
  "summary": "…", "evidence": "…", "open_issues": [] }
```

- `status`：`done` / `partial` / `blocked` / `need_permission`。
- 申请权限时加：`"needs_permission": [{"category": "network", "value": "full", "what": "要做什么", "why": "为什么"}]`。
- `permissions_used`：没有用到任何许可就写 `[]`。

## 审查报告 JSON（debugger 写，`wf.py pass/reject` 校验）

```json wf-review
{ "task": "T03", "round": 1, "verdict": "pass",
  "docs_in_sync": true, "perms_ok": true,
  "checks": "…",
  "findings": [{ "problem": "…", "file": "…", "line": 0, "severity": "…", "evidence": "…" }],
  "doubts": ["…"], "summary": "…" }
```

## 计划审计 JSON（auditor 写）

```json wf-audit
{ "plan_version": 1, "verdict": "approve",
  "strict_heavy_review": false,
  "blocking": [{ "code": "…", "where": "…", "problem": "…", "why_blocking": "…", "suggestion": "…" }],
  "non_blocking": [{ "where": "…", "note": "…" }],
  "topology_check": { "deps_complete": true, "parallel_groups_clean": true, "groups_ok": true, "notes": "" },
  "permissions_check": { "complete": true, "notes": "" } }
```

## worker 申请权限（派发方处理）

1. `wf.py hold T03`：列出每条申请，标明 manager 可批 / 必须问用户。
2. 批：`wf.py permit T03 --approve --by manager`，或问过用户后 `--approve --by user --note "用户原话"`。
3. 拒：`wf.py permit T03 --deny "理由"`。
4. 批准后把脚本给出的几行加进任务书的「权限」一节，`wf.py start T03`，再 send_message 让原 worker 接着做。

## pass 前的核对（派发方）

1. 审查 verdict 是 pass；
2. 交付报告 `structure_changed` 或 `doc_impact` 不是 none → 先更新 `ARCHITECTURE.md`（或相应文档），再 `wf.py pass T03 --docs-updated`；
3. debugger 的 `docs_in_sync` 为 false → 先补文档；
4. 交付报告列出了许可之外的权限 → 脚本会拦住，应当 reject；确认已补批才 `--perms-ok`。

## 停止消息模板（发给在跑的 worker，用 send_message）

收尾停止：

> 【收尾停止】项目要停下了。请把手上这一小步做到可交付的状态就停：能做完就做完并在交付报告里写 done；做不完就写 partial，写明做到哪、还剩什么。不要开始新的改动。写好报告就结束。

立即停止（发给"放行到完成"名单之外的 worker 之前可以先发这一条，让它自己收）：

> 【立即停止】立刻停下。如果你正在做一个做到一半会很难收拾的操作，马上在报告里写明"在不可中断的操作中间，约 X 分钟到安全点"后结束回合，然后尽快到安全点。其余情况写好当前报告（partial）就结束。

让被中断的 worker 接着做：

> 【继续】之前被中断了。先读你自己的交付报告，再看 git status 和 git diff，看清做到哪了，从那里接着做，别重做。{批准了什么权限的话写在这里。}

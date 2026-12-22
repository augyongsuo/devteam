# DevTeam

在 Codex、ZCode 和 DeepSeek Harness（DSH）中，把一次开发任务拆成可分派、可复审、可暂停的工作流。任务依赖、进度和交付报告保存在项目的 `.workflow/` 下，换会话后可以接着做。

举例来说，你可以让开发队给一个命令行工具增加 CSV 导出。先和规划师确定字段、编码和空值规则，再让实现与测试任务按依赖推进。复审发现缺失用例时，原任务带着意见退回，修改后重新验收。

## 选择一个平台

需要 Python 3.12 和 Git。工作流脚本使用 Python 标准库。请先将仓库克隆到本地，选择与你的宿主对应的一行。

```sh
git clone https://github.com/augyongsuo/devteam.git
cd devteam
```

| 平台 | 安装 | 使用说明 |
| --- | --- | --- |
| Codex | 将 `codex/plugins/dev-team/skills/dev-team` 整个目录复制到 `~/.agents/skills/dev-team`，也可使用 `codex/` 下的本地插件市场。二选一。 | [调度与角色说明](codex/plugins/dev-team/skills/dev-team/SKILL.md) |
| ZCode | 在插件市场添加本地 `zcode/` 目录，安装 dev-team，按提示完成角色配置后新开任务。 | [安装与更新](zcode/dev-team/README.md) |
| DSH | 将 `dsh/dev-team` 复制到 `~/.dsh/skills/dev-team`，在新会话中启用团队协作。另有可选的 [看板插件](dsh/dev-team-board/README.md)。 | [DSH 使用说明](dsh/dev-team/README.md) |

已有同名技能时请先备份。各平台的模型、角色和会话接口不同，请核对所用模型是否可用。不要在一个项目里同时运行多个调度器。

## 第一次使用

在要开发的项目根目录打开新会话，建议先用临时 Git 项目试跑。

1. 输入“用 dev-team 开始：给命令行工具添加 CSV 导出，并为中文和空值写测试”。ZCode 使用 `/dev-team 开始：…`。
2. 按提示进入规划会话，确认需求、依赖和验收条件。计划通过审查后，回到调度会话继续。
3. 用“状态”查看进度，用“看板”查看任务、依赖和审查状态。
4. 用“停止”收尾暂停，用“继续”恢复。立即停止不会撤销已写入的文件。

## 权限与隐私

- 角色权限说明由代理遵守，实际访问控制由宿主和操作系统提供。请检查文件、网络、安装依赖和 Git 权限。
- Codex 版新项目默认启用本地 Git 自动提交。先阅读项目的 `.workflow/config.json`，检查暂存区和提交策略。不要在未检查内容的情况下推送。
- 工作记录和看板可能包含需求原文、文件路径、会话标识及报告。建议将 `.workflow/` 加入目标项目的忽略规则，分享前检查已有跟踪文件。DSH 看板会在浏览器本地缓存数据。
- ZCode 的监视功能会读取本机运行日志。多代理任务可能增加模型用量。提交问题时请提供最小复现，隐去账号、密钥和真实项目数据。

## 本地验证

在仓库根目录运行所需平台的测试。测试会创建临时项目，部分测试保留现场供排查。看板离线测试需要 Node.js。

```sh
python codex/plugins/dev-team/skills/dev-team/scripts/selftest.py
python zcode/dev-team/skills/dev-team/scripts/selftest.py
python dsh/dev-team/scripts/selftest.py
node dsh/dev-team-board/offline-test.mjs
```

这些测试覆盖本地脚本、状态流转或模拟的看板接口。宿主中的真实模型调用需另行验证。

## 许可

[MIT](LICENSE)。本项目为社区工具，使用各平台时仍需自行安装相应宿主并配置模型访问。

# @local/dsh-dev-team-board

在 DSH 网页界面顶栏加一个「**看板**」标签，直接显示 dev-team 工作流的项目看板——不用再双击 `.workflow/board.html`。

## 它带来什么

顶栏标签（和「对话 / 轨迹 / 上下文 / 编队」并排）里三个视图：

- **看板**：按大步骤（S1/S2…）分组，每组一条进度条 + 状态列网格。每列标题下有灰色小字说明该状态的含义；卡片左侧有一条状态色条，显示编号、标题、难度、父任务、审查轮次、并行组、worker。已完成卡片半透明。
  - 主列：待开始 / 进行中 / 待审查 / 打回修改 / 被中断 / 阻塞 / 已完成
  - 低频列（有内容才出现）：待复核 / 等权限 / 已跳过
- **任务树**：按大步骤分组，五列网格对齐（难度 / 编号 / 标题 / 状态 / 依赖）。父任务可折叠，子任务缩进显示。
- **拓扑**：渲染数据里现成的 `topology_svg`，限高可滚动，附一行图例说明。

顶部还有项目名、阶段、计划版本、完成度进度条、状态统计、生成时间、刷新按钮。

## 数据怎么来

不需要填路径、不需要粘贴，全自动：

1. 插槽 `conversation.view` 的 `inject` 回调把**当前会话 id** 传进来；
2. 组件从 `ctx.sessions.list`（SnapshotStore，读法 `getSnapshot().value`）拿到该会话的 `cwd`；
3. 用 `ctx.remote.workspaceFiles.read(sessionId, path, {})` 读 `<cwd>/.workflow/board-data.js`；
4. 剥掉 `window.WF_DATA = ` 前缀和结尾分号后 `JSON.parse`；
5. 成功时每 5 秒重读一次（卸载时清定时器），并把数据缓存到 `localStorage`，下次打开先显示上次的看板。

## 文件结构

| 文件 | 作用 |
|---|---|
| `index.js` | Host 半，空壳（`export function apply() {}`），渲染全在客户端 |
| `client.js` | 全部逻辑：插槽注册、数据读取、三视图渲染、CSS 注入、错误边界 |
| `cordis.patch.yml` | 插入 Host 插件行 |
| `locale/zh.json`、`locale/en.json` | 插件在市场/设置里的标题与描述 |
| `icon.svg` | 插件图标 |
| `offline-test.mjs` | 离线测试台：最小 React + ctx 垫片，真实执行 client.js |

## 已知的坑（改这个插件前先读）

用 DSH 的客户端插件机制时踩过的，都写在这里避免重犯：

1. **`inject` 必须声明到具体服务名**。访问 `ctx.remote.workspaceFiles` 就要在顶层 `inject` 写 `'remote.workspaceFiles'`（不能只写 `'remote'`），否则 Cordis 抛 `cannot get property "X" without inject`。`sessions` 同理。
2. **`ctx.sessions.list` 不是 remote 调用**，是客户端 SnapshotStore，读法 `store.getSnapshot().value`，值是 `{ ids, byId, phase }`。
3. **`remote.workspaceFiles.read` 必须传 3 个业务参数**：`(sessionId, path, range)`。少一个网关直接报 `expected 3 business argument(s)... got 2`。只要首页就传 `{}`。
4. **返回值是 `RemoteResult` 信封**：`{ ok: true, value }`，`value` 是 `WorkspaceFileText`，正文在 `.text`。
5. **改 `package.json` 后要重启 Host 或 toggle 插件行**。DSH 只在 Loader entry 启动/重启时读 manifest，光刷新页面不生效。
6. **bundle 响应带 `immutable` 缓存头**，revision 由文件 mtime/ctime/size 决定。改完 client.js 后 toggle 插件行（disable→enable）能触发重新加载，必要时重启 Host。

## 离线测试

```bash
node offline-test.mjs
```

垫片模拟了 Cordis 的 inject 访问检查（Proxy）、SnapshotStore 读法、`read` 三参数校验和 `RemoteResult` 信封，所以上面第 1、3、4 条错误离线就能抓到。输出应包含：

```
declared inject: slots, locale, remote, remote.workspaceFiles, sessions
contributions registered: [ 'conversation.view#dev-team-board' ]
render OK
data path OK
```

## 主题

容器、文字、边框全部走 `--dsw-alias-*` token，**浅色/深色模式自动适配**。拓扑视图的 SVG 是 Python 脚本生成的亮色系，由 CSS 覆盖成主题色（状态色用 `color-mix` 混入底色）。只有极少数状态语义色是字面量。

## 限制

- 读取需要至少一个存活会话（插槽会给当前会话 id，正常情况总满足）。
- 拓扑是 `topology_svg` 的透传，不重新布局；图很大时在卡片内滚动。
- 卡片只读，没有点击进详情。

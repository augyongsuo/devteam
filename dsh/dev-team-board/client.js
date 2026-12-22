/**
 * @local/dsh-dev-team-board — Client half.
 *
 * One conversation view tab ("看板") that renders the dev-team workflow
 * project board inside the DSH GUI.
 *
 * Data path: reads <session cwd>/.workflow/board-data.js through
 * `ctx.remote.workspaceFiles.read`, re-reads every 5 seconds while the tab
 * is visible. The session id is injected by the slot.
 *
 * Views: board columns / task tree / topology.
 *
 * Theming: every container, text, and border uses --dsw-alias-* tokens.
 * Only status semantic colors are literals, because the board is data
 * visualization.
 */

window.__ModuleLoader__.load({
  id: '@local/dsh-dev-team-board',
  factory(require) {
    const React = require('react');
    const h = React.createElement;

    const NS = 'dev-team-board';
    const REFRESH_MS = 5000;

    /** Board columns, in display order. The first seven always render; the last three only when non-empty. */
    const MAIN_COLS = ['todo', 'doing', 'review', 'rework', 'interrupted', 'blocked', 'done'];
    const LOW_COLS = ['recheck', 'need_perm', 'skipped'];
    const COL_KEY = col => `col.${col}`;

    const zh = {
      nav: '看板',
      'tab.board': '看板',
      'tab.tree': '任务树',
      'tab.topo': '拓扑',
      'col.todo': '待开始',
      'col.doing': '进行中',
      'col.review': '待审查',
      'col.rework': '打回修改',
      'col.interrupted': '被中断',
      'col.blocked': '阻塞',
      'col.done': '已完成',
      'col.recheck': '待复核',
      'col.need_perm': '等权限',
      'col.skipped': '已跳过',
      'hint.todo': '等着被派给 worker',
      'hint.doing': 'worker 正在做',
      'hint.review': '等 debugger 审查',
      'hint.rework': '审查打回，要改',
      'hint.interrupted': '被停止打断，改动还在',
      'hint.blocked': '卡住了，等你裁决',
      'hint.done': '审查通过并存档',
      'hint.recheck': '上游改了，要重验',
      'hint.need_perm': '申请了额外权限',
      'hint.skipped': '计划里跳过了',
      refresh: '刷新',
      loading: '读取中…',
      noData: '这个工作区没有看板。在项目里跑一次 wf.py board（或用 dev-team 开工）后会自动显示。',
      noTasks: '还没有任务数据。',
      noTopo: '暂无拓扑数据',
      topoCap: '从左到右是执行波次，箭头是先后的依赖关系；框的颜色是任务当前状态。',
      stepProgress: '{done}/{total}',
      childrenLabel: '子任务',
      groupLabel: '父任务',
      phase: '阶段 {phase}',
      plan: '计划 v{version}',
      progress: '已完成 {done}/{total}',
      generatedAt: '生成于 {time}',
      reviewRound: '审查 {n} 轮',
      parallelGroup: '并行组 {group}',
      tier: '难度 {tier}',
    };

    const en = {
      nav: 'Board',
      'tab.board': 'Board',
      'tab.tree': 'Task tree',
      'tab.topo': 'Topology',
      'col.todo': 'To do',
      'col.doing': 'Doing',
      'col.review': 'In review',
      'col.rework': 'Rework',
      'col.interrupted': 'Interrupted',
      'col.blocked': 'Blocked',
      'col.done': 'Done',
      'col.recheck': 'Recheck',
      'col.need_perm': 'Needs approval',
      'col.skipped': 'Skipped',
      'hint.todo': 'waiting for a worker',
      'hint.doing': 'a worker is on it',
      'hint.review': 'waiting for debugger',
      'hint.rework': 'rejected, needs changes',
      'hint.interrupted': 'stopped; edits remain',
      'hint.blocked': 'stuck, needs your call',
      'hint.done': 'reviewed and archived',
      'hint.recheck': 'upstream changed, re-verify',
      'hint.need_perm': 'extra permission asked',
      'hint.skipped': 'skipped by the plan',
      refresh: 'Refresh',
      loading: 'Loading…',
      noData: 'No board in this workspace yet. Run wf.py board in the project (or start with dev-team) and it shows up here.',
      noTasks: 'No task data yet.',
      noTopo: 'No topology data',
      topoCap: 'Waves run left to right, arrows are dependencies, and each box is tinted by its task status.',
      stepProgress: '{done}/{total}',
      childrenLabel: 'Child tasks',
      groupLabel: 'Parent task',
      phase: 'Phase {phase}',
      plan: 'Plan v{version}',
      progress: 'Done {done}/{total}',
      generatedAt: 'Generated {time}',
      reviewRound: 'Review round {n}',
      parallelGroup: 'Parallel group {group}',
      tier: 'Tier {tier}',
    };

    const css = `
/* Layout shell — the whole tab body */
.dtb-section{display:flex;flex-direction:column;gap:12px;padding:14px 18px;overflow:auto;height:100%;color:var(--dsw-alias-label-primary);font-size:13.5px;line-height:22px}
.dtb-toolbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;flex:0 0 auto;padding-bottom:10px;border-bottom:1px solid var(--dsw-alias-border-l1)}
.dtb-spacer{flex:1 1 auto}
.dtb-body{flex:1 1 auto;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:14px}
.dtb-heading{margin:0;font-size:16px;font-weight:600;letter-spacing:-0.01em}

/* Toolbar: segmented control for view switching */
.dtb-tabs{display:inline-flex;gap:0;border:1px solid var(--dsw-alias-border-l2);border-radius:8px;overflow:hidden;background:var(--dsw-alias-bg-layer-1)}
.dtb-tab{border:0;background:transparent;padding:6px 16px;cursor:pointer;font:inherit;font-size:13px;line-height:18px;color:var(--dsw-alias-label-secondary);transition:background .12s ease,color .12s ease}
.dtb-tab:hover{background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-primary)}
.dtb-tab:focus-visible{outline:2px solid var(--dsw-focus-ring-color,var(--dsw-alias-brand-primary));outline-offset:-2px}
.dtb-tab + .dtb-tab{border-left:1px solid var(--dsw-alias-border-l1)}
.dtb-tab[data-on=true]{background:var(--dsw-alias-bg-module-platform);color:var(--dsw-alias-label-primary);font-weight:500}

/* Buttons */
.dtb-button{background:var(--dsw-alias-bg-layer-1);border:1px solid var(--dsw-alias-border-l2);border-radius:6px;color:var(--dsw-alias-label-primary);cursor:pointer;font:inherit;font-size:12.5px;line-height:18px;padding:5px 12px;transition:background .12s ease,border-color .12s ease}
.dtb-button:hover:enabled{background:var(--dsw-alias-bg-layer-2);border-color:var(--dsw-alias-border-l3)}
.dtb-button:focus-visible{outline:2px solid var(--dsw-focus-ring-color,var(--dsw-alias-brand-primary));outline-offset:1px}
.dtb-button:disabled{color:var(--dsw-alias-label-tertiary);cursor:default}
.dtb-button[data-variant=primary]{background:var(--dsw-alias-brand-primary);border-color:var(--dsw-alias-brand-primary);color:var(--dsw-alias-label-on-color)}
.dtb-button[data-variant=primary]:hover:enabled{opacity:.88}

/* Meta / status lines */
.dtb-meta{color:var(--dsw-alias-label-tertiary);font-size:12px;line-height:18px;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.dtb-meta .dtb-sep{color:var(--dsw-alias-border-l3)}
.dtb-stats{color:var(--dsw-alias-label-tertiary);font-size:12px;display:flex;gap:6px;align-items:baseline;flex-wrap:wrap}
.dtb-hint{margin:0;color:var(--dsw-alias-label-tertiary);font-size:12px;line-height:18px}
.dtb-error{color:var(--dsw-alias-state-error-primary,var(--dsw-alias-label-primary));font-size:12.5px;overflow-wrap:anywhere}
.dtb-ok{color:var(--dsw-alias-state-success-primary);font-size:12.5px}

/* Project header */
.dtb-head{display:flex;flex-direction:column;gap:4px}
.dtb-head .dtb-title{font-size:16px;font-weight:600;margin:0;letter-spacing:-0.01em}
.dtb-bar{height:5px;border-radius:3px;background:var(--dsw-alias-bg-layer-2);overflow:hidden;margin-top:4px}
.dtb-bar i{display:block;height:100%;background:var(--dsw-alias-state-done-primary);border-radius:3px;transition:width .4s ease}

/* ---- Board view: step sections ---- */
.dtb-board{display:flex;flex-direction:column;gap:18px}
.dtb-step{border:1px solid var(--dsw-alias-border-l1);border-radius:10px;padding:14px 16px;background:var(--dsw-alias-bg-layer-1)}
.dtb-step-head{margin:0 0 6px;font-size:14px;font-weight:600;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;color:var(--dsw-alias-label-primary);letter-spacing:-0.01em}
.dtb-step-head .dtb-sub{font-size:12px;font-weight:400;color:var(--dsw-alias-label-tertiary)}
.dtb-cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;margin-top:10px}
.dtb-col-title{font-size:11.5px;margin:0 0 4px;color:var(--dsw-alias-label-secondary);font-weight:600;letter-spacing:.02em;display:flex;align-items:center;gap:6px}
.dtb-col-title::before{content:'';display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--dsw-alias-label-tertiary);opacity:.65;flex:0 0 auto}
.dtb-col-count{margin-left:auto;font-weight:400;color:var(--dsw-alias-label-tertiary);font-size:11px;background:var(--dsw-alias-bg-layer-3);border-radius:8px;padding:0 6px;line-height:16px}
.dtb-col-hint{margin:0 0 8px;font-size:11px;line-height:15px;color:var(--dsw-alias-label-tertiary);opacity:.75;min-height:15px}
.dtb-col-title[data-col="todo"]::before{background:var(--dsw-alias-state-idle-primary)}
.dtb-col-title[data-col="doing"]::before{background:var(--dsw-alias-state-business-primary)}
.dtb-col-title[data-col="review"]::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-col-title[data-col="rework"]::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-col-title[data-col="interrupted"]::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-col-title[data-col="blocked"]::before{background:var(--dsw-alias-state-error-primary)}
.dtb-col-title[data-col="done"]::before{background:var(--dsw-alias-state-done-primary)}
.dtb-cards{display:flex;flex-direction:column;gap:6px;min-height:28px}

/* ---- Task cards: left accent bar, no white fill ---- */
.dtb-tcard{
  position:relative;border-radius:6px;padding:8px 10px 8px 14px;font-size:12.5px;line-height:1.5;
  border:1px solid var(--dsw-alias-border-l1);background:var(--dsw-alias-bg-layer-2);
  color:var(--dsw-alias-label-primary);overflow-wrap:anywhere;
  transition:border-color .12s ease,background .12s ease;
}
.dtb-tcard::before{content:'';position:absolute;left:0;top:0;bottom:0;width:3px;border-radius:3px 0 0 3px}
.dtb-tcard b{font-size:13px;color:var(--dsw-alias-label-primary);font-weight:600}
.dtb-tcard .dtb-sub{color:var(--dsw-alias-label-tertiary);font-size:11.5px;margin-top:3px}
.dtb-tcard:hover{border-color:var(--dsw-alias-border-l2);background:var(--dsw-alias-bg-layer-3)}
.dtb-tcard.dtb-s-todo::before{background:var(--dsw-alias-state-idle-primary)}
.dtb-tcard.dtb-s-doing::before{background:var(--dsw-alias-state-business-primary)}
.dtb-tcard.dtb-s-review::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-tcard.dtb-s-rework::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-tcard.dtb-s-interrupted::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-tcard.dtb-s-blocked::before{background:var(--dsw-alias-state-error-primary)}
.dtb-tcard.dtb-s-recheck::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-tcard.dtb-s-need_perm::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-tcard.dtb-s-done::before{background:var(--dsw-alias-state-done-primary)}
.dtb-tcard.dtb-s-done{opacity:.72}
.dtb-tcard.dtb-s-done:hover{opacity:1}
.dtb-tcard.dtb-s-skipped{opacity:.5;text-decoration:line-through}

/* Parent chip on cards */
.dtb-pchip{display:inline-block;font-size:11px;border-radius:4px;padding:0 5px;background:var(--dsw-alias-bg-layer-3);color:var(--dsw-alias-label-tertiary);margin-right:4px;white-space:nowrap;border:1px solid var(--dsw-alias-border-l1)}

/* ---- Tree view: aligned grid rows, not crammed inline spans ---- */
.dtb-tree{border:1px solid var(--dsw-alias-border-l1);border-radius:10px;padding:8px 14px 12px;background:var(--dsw-alias-bg-layer-1)}
.dtb-tree-step{border-top:1px solid var(--dsw-alias-border-l1);padding:10px 0}
.dtb-tree-step:first-child{border-top:0;padding-top:4px}
.dtb-tree-body{display:flex;flex-direction:column;gap:1px;margin-top:6px}
.dtb-tree-group{margin-top:2px}
.dtb-subtree{margin:2px 0 6px 16px;border-left:2px solid var(--dsw-alias-border-l1);padding-left:10px;display:flex;flex-direction:column;gap:1px}
.dtb-group-head{display:flex;gap:8px;align-items:center;flex-wrap:wrap;background:none;border:0;padding:4px 6px;cursor:pointer;font:inherit;color:var(--dsw-alias-label-primary);border-radius:5px;margin-left:-6px;text-align:left}
.dtb-group-head:hover{background:var(--dsw-alias-bg-layer-2)}
.dtb-group-head:focus-visible{outline:2px solid var(--dsw-focus-ring-color,var(--dsw-alias-brand-primary))}
.dtb-group-head b{font-size:13px;font-weight:600}
.dtb-group-head .dtb-sub{color:var(--dsw-alias-label-tertiary);font-size:11.5px;font-weight:400}
.dtb-step-head-btn b{font-size:13.5px}
.dtb-caret{display:inline-block;width:10px;color:var(--dsw-alias-label-tertiary);font-size:10px;flex:0 0 10px}

/* One task row: CSS grid keeps every column aligned across rows */
.dtb-row-grid{display:grid;grid-template-columns:34px 58px minmax(0,1fr) 118px auto;gap:10px;align-items:center;padding:4px 6px;border-radius:5px;font-size:12.5px;line-height:18px;color:var(--dsw-alias-label-primary)}
.dtb-row-grid:hover{background:var(--dsw-alias-bg-layer-2)}
.dtb-row-grid .dtb-tier{justify-self:start}
.dtb-row-id{font-size:12.5px;font-weight:600;color:var(--dsw-alias-label-primary);font-variant-numeric:tabular-nums}
.dtb-row-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--dsw-alias-label-primary)}
.dtb-row-status{justify-self:start}
.dtb-row-dep{font-size:11px;color:var(--dsw-alias-label-tertiary);white-space:nowrap;justify-self:end}

/* Pills: dot + text, no heavy background block */
.dtb-pill{display:inline-flex;align-items:center;gap:4px;font-size:11px;line-height:16px;white-space:nowrap;color:var(--dsw-alias-label-tertiary)}
.dtb-pill::before{content:'';display:inline-block;width:5px;height:5px;border-radius:50%;background:var(--dsw-alias-state-idle-primary)}
.dtb-pill.dtb-s-todo::before{background:var(--dsw-alias-state-idle-primary)}
.dtb-pill.dtb-s-doing::before{background:var(--dsw-alias-state-business-primary)}
.dtb-pill.dtb-s-review::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-pill.dtb-s-rework::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-pill.dtb-s-interrupted::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-pill.dtb-s-blocked::before{background:var(--dsw-alias-state-error-primary)}
.dtb-pill.dtb-s-recheck::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-pill.dtb-s-need_perm::before{background:var(--dsw-alias-state-warn-primary)}
.dtb-pill.dtb-s-done::before{background:var(--dsw-alias-state-done-primary)}
.dtb-pill.dtb-s-skipped::before{background:var(--dsw-alias-state-idle-primary)}

/* Tier chips: subtle left color + text, no background block */
.dtb-tier{font-size:11px;border-radius:4px;padding:1px 5px;white-space:nowrap;border:1px solid var(--dsw-alias-border-l1);background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-secondary)}
.dtb-tier-l{color:var(--dsw-alias-state-done-primary)}
.dtb-tier-m{color:var(--dsw-alias-state-business-primary)}
.dtb-tier-h{color:var(--dsw-alias-state-warn-primary)}

.dtb-dep{color:var(--dsw-alias-label-tertiary);font-size:11.5px}
.dtb-empty{color:var(--dsw-alias-label-tertiary);padding:32px 0;text-align:center;font-size:13px}

/* Topology: the generated SVG has a fixed pixel size; bound it so a wide graph
   scrolls inside a compact card instead of stretching the whole tab. */
.dtb-topo{border:1px solid var(--dsw-alias-border-l1);border-radius:10px;padding:10px;background:var(--dsw-alias-bg-layer-1);overflow:auto;max-height:min(52vh,460px)}
.dtb-topo svg{display:block;width:auto;height:auto;max-width:100%}
.dtb-topo-cap{margin:0 0 8px;font-size:11.5px;color:var(--dsw-alias-label-tertiary)}
/* ---- Topology dark-mode override: light SVG fills become dark-theme fills ---- */
.dtb-topo .node rect{fill:var(--dsw-alias-bg-layer-2)!important;stroke:var(--dsw-alias-border-l2)!important}
.dtb-topo .node:hover rect,.dtb-topo .node:focus rect{stroke:var(--dsw-alias-border-l3)!important;stroke-width:2.4}
.dtb-topo .nid{fill:var(--dsw-alias-label-primary)!important}
.dtb-topo .ntier{fill:var(--dsw-alias-label-tertiary)!important}
.dtb-topo .nstep{fill:var(--dsw-alias-label-tertiary)!important}
.dtb-topo .ntitle{fill:var(--dsw-alias-label-primary)!important}
.dtb-topo .nrej{fill:var(--dsw-alias-state-error-primary)!important}
.dtb-topo .nint{fill:var(--dsw-alias-state-warn-primary)!important}
.dtb-topo .wave{fill:var(--dsw-alias-label-tertiary)!important}
.dtb-topo .edge{stroke:var(--dsw-alias-border-l2)!important}
.dtb-topo .edge.hl{stroke:var(--dsw-alias-label-primary)!important}
.dtb-topo .pgroup{fill:var(--dsw-alias-bg-layer-1)!important;stroke:var(--dsw-alias-border-l2)!important}
.dtb-topo .pglabel{fill:var(--dsw-alias-label-tertiary)!important}
.dtb-topo .junc rect{fill:var(--dsw-alias-bg-layer-2)!important;stroke:var(--dsw-alias-border-l2)!important}
.dtb-topo .junc text{fill:var(--dsw-alias-label-primary)!important}
.dtb-topo .st-todo rect{fill:var(--dsw-alias-bg-layer-2)!important}
.dtb-topo .st-doing rect{fill:color-mix(in srgb, var(--dsw-alias-state-business-primary) 18%, var(--dsw-alias-bg-layer-2))!important}
.dtb-topo .st-review rect{fill:color-mix(in srgb, var(--dsw-alias-state-warn-primary) 18%, var(--dsw-alias-bg-layer-2))!important}
.dtb-topo .st-rework rect{fill:color-mix(in srgb, var(--dsw-alias-state-warn-primary) 18%, var(--dsw-alias-bg-layer-2))!important}
.dtb-topo .st-blocked rect{fill:color-mix(in srgb, var(--dsw-alias-state-error-primary) 18%, var(--dsw-alias-bg-layer-2))!important}
.dtb-topo .st-recheck rect{fill:color-mix(in srgb, var(--dsw-alias-state-warn-primary) 18%, var(--dsw-alias-bg-layer-2))!important}
.dtb-topo .st-need_perm rect{fill:color-mix(in srgb, var(--dsw-alias-state-warn-primary) 18%, var(--dsw-alias-bg-layer-2))!important}
.dtb-topo .st-interrupted rect{fill:var(--dsw-alias-bg-layer-2)!important;stroke-dasharray:5 3}
.dtb-topo .st-done rect{fill:color-mix(in srgb, var(--dsw-alias-state-done-primary) 18%, var(--dsw-alias-bg-layer-2))!important}
.dtb-topo .st-skipped rect{fill:var(--dsw-alias-bg-layer-2)!important}
.dtb-topo .st-skipped .ntitle{text-decoration:line-through}

/* ---- Tree alignment: consistent indent for task rows ---- */
.dtb-tree-list li{padding:4px 0;font-size:13px;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap;color:var(--dsw-alias-label-primary)}
.dtb-subtree{margin:4px 0 4px 14px;border-left:2px solid var(--dsw-alias-border-l1);padding-left:12px}
.dtb-subtree .dtb-tree-list li{padding-left:0}
.dtb-tree-list li > span:first-child{flex-shrink:0}
.dtb-tree-list li b{flex-shrink:0;min-width:52px}
.dtb-tree-list li .dtb-pill{margin-left:auto}
`;

    function insertStyles() {
      if (typeof document === 'undefined') return;
      const tag = 'dsh-dev-team-board/client.css';
      // Replace instead of skipping: a hot-reloaded bundle must not keep serving
      // the previous CSS from a stale style tag.
      const previous = document.querySelector(`style[data-plugin-css=${JSON.stringify(tag)}]`);
      if (previous !== null) previous.remove();
      const style = document.createElement('style');
      style.dataset.plugin = '@local/dsh-dev-team-board';
      style.dataset.pluginCss = tag;
      style.textContent = css;
      document.head.appendChild(style);
    }

    /** Unwrap one Remote result, surfacing its business error message. */
    async function unwrap(pending) {
      const response = await pending;
      if (response !== null && typeof response === 'object' && response.ok !== true) {
        const error = new Error(response.error?.message ?? response.error?.code ?? 'request failed');
        error.code = response.error?.code;
        throw error;
      }
      // Some remotes resolve the plain value; pass it through.
      return response !== null && typeof response === 'object' && 'value' in response ? response.value : response;
    }

    /**
     * Pick a session id from the client `sessions` service.
     *
     * `ctx.sessions.list` is a SnapshotStore, not a Remote call. Its read API is
     * `getSnapshot()` returning `{ value }`, where the value is
     * `SessionListState { ids, byId, phase }`. Several store shapes are tolerated
     * so a minor implementation change costs one branch instead of a blank page.
     *
     * @param sessions - the injected `ctx.sessions` service, possibly undefined.
     * @returns the newest usable session id, or null when none is available.
     */
    function pickSessionId(sessions) {
      try {
        if (sessions === null || typeof sessions !== 'object') return null;
        const store = sessions.list;
        if (store === null || typeof store !== 'object') return null;

        // SnapshotStore: getSnapshot() -> { value }; older shapes expose the
        // value directly as `.state` or through `.get()`.
        let snapshot;
        if (typeof store.getSnapshot === 'function') snapshot = store.getSnapshot();
        else if (typeof store.get === 'function') snapshot = store.get();
        else snapshot = store.state ?? store;

        const state = snapshot !== null && typeof snapshot === 'object' && 'value' in snapshot
          ? snapshot.value
          : snapshot;
        if (state === null || typeof state !== 'object') return null;

        const ids = Array.isArray(state.ids) ? state.ids : [];
        const byId = state.byId !== null && typeof state.byId === 'object' ? state.byId : {};
        const usable = ids.filter(id => typeof id === 'string' && id.length > 0);
        if (usable.length === 0) return null;

        // Prefer a live, non-blank, non-subagent row: a blank New Session has no
        // workspace header yet, which makes file reads fail authorization.
        const ranked = [...usable].sort((left, right) => {
          const a = byId[left] ?? {};
          const b = byId[right] ?? {};
          const score = entry => (entry.blank === true ? 1 : 0) + (entry.origin === 'subagent' ? 2 : 0);
          return score(a) - score(b) || (b.updatedAt ?? 0) - (a.updatedAt ?? 0);
        });
        return ranked[0];
      } catch (_) {
        return null;
      }
    }

    /**
     * Read one file through the workspaceFiles remote.
     *
     * The generated client method is `read(sessionId, path, range, signal)`;
     * `range` selects a line window (omit for the first page). Returns
     * `{ text }` on success and `{ error }` describing the failure, so the page
     * can show why a read did not work instead of a generic message.
     *
     * @returns `{ text: string } | { error: string, raw?: string }`.
     */
    async function readWorkspaceFile(remote, sessionId, path) {
      const files = remote?.workspaceFiles;
      if (files === null || typeof files !== 'object') {
        return { error: 'remote.workspaceFiles 命名空间不存在。' };
      }
      if (typeof files.read !== 'function') {
        const names = Object.keys(files).join(', ') || '(空)';
        return { error: `remote.workspaceFiles 没有 read 方法，现有成员：${names}` };
      }
      try {
        // The gateway requires all THREE business arguments: (sessionId, path, range).
        // `range` selects a line window; an empty object asks for the first page.
        // The optional fourth argument is an AbortSignal.
        const response = await files.read(sessionId, path, {});
        const raw = safeJson(response);
        // RemoteResult envelope: { ok: true, value } | { ok: false, error }.
        if (response !== null && typeof response === 'object' && 'ok' in response) {
          if (response.ok !== true) {
            const code = response.error?.code ?? '(无 code)';
            const message = response.error?.message ?? '(无 message)';
            return { error: `远端拒绝：${code} — ${message}`, raw };
          }
          const value = response.value;
          if (typeof value === 'string') return { text: value };
          if (typeof value?.text === 'string') return { text: value.text };
          return { error: `返回结构无 text 字段，实际：${raw}`, raw };
        }
        // Defensive: a plain value (older carrier) is also acceptable.
        if (typeof response === 'string') return { text: response };
        if (typeof response?.text === 'string') return { text: response.text };
        return { error: `返回结构无法识别：${raw}`, raw };
      } catch (error) {
        return { error: `调用抛出：${String(error?.message ?? error)}`, raw: String(error?.stack ?? '') };
      }
    }

    /** Best-effort JSON snapshot of a remote value for on-screen diagnostics. */
    function safeJson(value) {
      try {
        const text = JSON.stringify(value);
        if (typeof text !== 'string') return String(value);
        return text.length > 600 ? `${text.slice(0, 600)}…` : text;
      } catch (_) {
        return Object.prototype.toString.call(value);
      }
    }

    /** Compose the board-data.js path under one workspace directory. */
    function boardDataPath(workspace) {
      const trimmed = String(workspace ?? '').trim().replace(/[\\/]+$/, '');
      if (trimmed.length === 0) return '';
      return `${trimmed}\\.workflow\\board-data.js`;
    }

    /**
     * Parse board-data.js content: strip the `window.WF_DATA = ` prefix and
     * the trailing semicolon, then JSON.parse. Returns null on failure.
     */
    function parseBoardData(text) {
      const body = String(text ?? '')
        .trim()
        .replace(/^window\.WF_DATA\s*=\s*/, '')
        .replace(/;\s*$/, '');
      if (body.length === 0) return null;
      try {
        const data = JSON.parse(body);
        if (data === null || typeof data !== 'object') return null;
        return data;
      } catch (_) {
        return null;
      }
    }

    /** Status pill for the tree view, using the data's own localized label. */
    function statusPill(task) {
      const label = task?.status_label ?? task?.status ?? '';
      return h('span', { className: `dtb-pill dtb-s-${task?.status ?? 'todo'}` }, label);
    }

    /** Tier chip class: light / mid / high, anything else falls back to mid. */
    function tierClass(tier) {
      if (tier === 'light') return 'l';
      if (tier === 'high') return 'h';
      return 'm';
    }

    function DevTeamBoardSection({ t, remote, sessions, sessionId }) {
      const [view, setView] = React.useState('board');
      const [mode, setMode] = React.useState('connecting'); // connecting | remote | empty
      // No cross-workspace state on purpose: the board shown is always the one
      // in THIS session's workspace. A previous visit's data must never leak
      // into another project's tab, so nothing is cached or remembered here.
      const [data, setData] = React.useState(null);
      const [errorText, setErrorText] = React.useState(null);
      const [notice, setNotice] = React.useState(null);
      const [busy, setBusy] = React.useState(false);
      const [collapsed, setCollapsed] = React.useState({});

      /** Adopt a successfully parsed payload. */
      const adopt = React.useCallback(parsed => {
        setData(parsed);
      }, []);

      /**
       * Resolve where this session's board lives. Preferred: the session's own
       * `cwd` from the client catalog, as an absolute path. Fallback: the
       * workspace-relative path `.workflow/board-data.js` — the workspaceFiles
       * remote resolves it against THIS session's workspace root on the Host,
       * so no other project's data can appear here either way.
       */
      const resolveBoardPath = React.useCallback(() => {
        try {
          const store = sessions?.list;
          const snapshot = typeof store?.getSnapshot === 'function' ? store.getSnapshot() : undefined;
          const state = snapshot?.value;
          const row = state?.byId?.[sessionId];
          if (typeof row?.cwd === 'string' && row.cwd.length > 0) {
            return boardDataPath(row.cwd);
          }
        } catch (_) { /* fall through to the relative path */ }
        return '.workflow/board-data.js';
      }, [sessions, sessionId]);

      /** One full remote read attempt against the active session. */
      const readRemote = React.useCallback(async () => {
        if (typeof sessionId !== 'string' || sessionId.length === 0) {
          throw new Error('没有当前会话编号，无法读取文件。');
        }
        const path = resolveBoardPath();
        if (path === '') throw new Error('会话没有工作区路径。');
        const files = remote?.workspaceFiles;
        if (files === null || typeof files !== 'object' || typeof files.read !== 'function') {
          throw new Error('workspaceFiles.read 不可用（remote 未注入或没有该方法）。');
        }
        const read = await readWorkspaceFile(remote, sessionId, path);
        // Defensive: a missing result must surface as an error, never crash the
        // view with "reading 'error' of null".
        if (read === null || typeof read !== 'object') {
          throw new Error(`读取没有返回结果（路径 ${path}）。`);
        }
        if (read.error !== undefined) {
          // 404 / not-found on board-data.js is the normal "no board here yet",
          // not a failure worth a scary error line.
          const raw = `${read.error}`;
          if (/not-found|不存在|ENOENT|404/i.test(raw)) {
            const err = new Error(t('noData'));
            err.noBoard = true;
            throw err;
          }
          throw new Error(`读取失败：${read.error}（路径 ${path}）`);
        }
        const parsed = parseBoardData(read.text);
        if (parsed === null) {
          const err = new Error(t('noData'));
          err.noBoard = true;
          throw err;
        }
        return parsed;
      }, [remote, sessionId, resolveBoardPath, t]);

      /** Initial connect: read once; any failure shows "no board" for this workspace. */
      const connect = React.useCallback(async () => {
        setMode('connecting');
        setErrorText(null);
        try {
          const parsed = await readRemote();
          adopt(parsed);
          setMode('remote');
          setNotice(null);
        } catch (error) {
          setData(null);
          setMode('empty');
          setNotice(String(error?.message ?? error));
        }
      }, [readRemote, adopt]);

      React.useEffect(() => { connect(); /* once per section mount */ }, []); // eslint-disable-line react-hooks/exhaustive-deps

      /** Poll while the tab is visible; the workflow rewrites board-data.js often. */
      React.useEffect(() => {
        if (mode !== 'remote') return undefined;
        const timer = setInterval(async () => {
          try {
            const parsed = await readRemote();
            adopt(parsed);
            setErrorText(null);
          } catch (error) {
            setErrorText(String(error?.message ?? error));
          }
        }, REFRESH_MS);
        return () => clearInterval(timer);
      }, [mode, readRemote, adopt]);

      /** Manual reload: the only user action the tab needs. */
      const reload = async () => {
        setBusy(true);
        setErrorText(null);
        setNotice(null);
        try {
          const parsed = await readRemote();
          adopt(parsed);
          setMode('remote');
        } catch (error) {
          setData(null);
          setMode('empty');
          setNotice(String(error?.message ?? error));
        } finally {
          setBusy(false);
        }
      };

      const toggleGroup = id => {
        setCollapsed(previous => ({ ...previous, [id]: !previous[id] }));
      };

      const progress = data?.progress ?? {};
      const tasks = Array.isArray(data?.tasks) ? data.tasks : [];
      const steps = Array.isArray(data?.steps) ? data.steps : [];
      const doneCount = progress.done ?? 0;
      const totalCount = progress.total ?? 0;
      const barPercent = totalCount > 0 ? Math.round((doneCount * 100) / totalCount) : 0;
      const stats = [...MAIN_COLS, ...LOW_COLS]
        .filter(key => (progress[key] ?? 0) > 0)
        .map(key => `${t(COL_KEY(key))} ${progress[key]}`)
        .join(' · ');

      const renderBoard = () => {
        if (tasks.length === 0) return h('div', { className: 'dtb-empty' }, t('noTasks'));
        return h('div', { className: 'dtb-board' }, steps.map(step => {
          const mine = tasks.filter(task => task.step === step.id);
          if (mine.length === 0 && (step.groups ?? []).length === 0) return null;
          const stepProgress = step.progress ?? {};
          const stepDone = stepProgress.done ?? 0;
          const stepTotal = stepProgress.total ?? mine.length;
          const percent = stepTotal > 0 ? Math.round((stepDone * 100) / stepTotal) : 0;
          const lowShown = LOW_COLS.filter(col => mine.some(task => task.status === col));
          const cols = [...MAIN_COLS, ...lowShown];
          return h('div', { key: step.id, className: 'dtb-step' },
            h('h3', { className: 'dtb-step-head' },
              h('span', null, `${step.id} ${step.title ?? ''}`),
              h('span', { className: 'dtb-sub' },
                t('stepProgress', { done: stepDone, total: stepTotal })),
              step.dispatch_reason ? h('span', { className: 'dtb-sub' }, step.dispatch_reason) : null),
            h('div', { className: 'dtb-bar' }, h('i', { style: { width: `${percent}%` } })),
            h('div', { className: 'dtb-cols' }, cols.map(col => {
              const cards = mine.filter(task =>
                col === 'todo'
                  ? task.status === 'todo'
                  : task.status === col);
              return h('div', { key: col, className: 'dtb-col' },
                h('h4', { className: 'dtb-col-title', 'data-col': col },
                  h('span', null, t(COL_KEY(col))),
                  h('span', { className: 'dtb-col-count' }, String(cards.length))),
                h('p', { className: 'dtb-col-hint' }, t(`hint.${col}`)),
                h('div', { className: 'dtb-cards' }, cards.map(task => h(TaskCard, { key: task.id, task, t }))));
            })));
        }));
      };

      const renderTree = () => {
        if (tasks.length === 0) return h('div', { className: 'dtb-empty' }, t('noTasks'));
        return h('div', { className: 'dtb-tree' }, steps.map(step => {
          const directs = tasks.filter(task => task.step === step.id && !task.parent);
          const groups = Array.isArray(step.groups) ? step.groups : [];
          if (directs.length === 0 && groups.length === 0) return null;
          const stepProgress = step.progress ?? {};
          const open = step.id in collapsed ? !collapsed[step.id] : true;
          return h('div', { key: step.id, className: 'dtb-tree-step' },
            h('button', {
              type: 'button', className: 'dtb-group-head dtb-step-head-btn',
              onClick: () => toggleGroup(step.id),
              'aria-expanded': String(open),
            },
              h('span', { className: 'dtb-caret', 'aria-hidden': 'true' }, open ? '▾' : '▸'),
              h('b', null, `${step.id} ${step.title ?? ''}`),
              h('span', { className: 'dtb-sub' },
                t('stepProgress', {
                  done: stepProgress.done ?? 0,
                  total: stepProgress.total ?? directs.length + groups.length,
                }))),
            open ? h('div', { className: 'dtb-tree-body' },
              directs.map(task => h(TaskRow, { key: task.id, task, t })),
              groups.map(group => h(TreeGroup, {
                key: group.id, group, tasks, t, collapsed, toggleGroup,
              }))) : null);
        }));
      };

      const renderTopo = () => {
        if (typeof data?.topology_svg !== 'string' || data.topology_svg.length === 0) {
          return h('div', { className: 'dtb-empty' }, t('noTopo'));
        }
        return h('div', null,
          h('p', { className: 'dtb-topo-cap' }, t('topoCap')),
          h('div', {
            className: 'dtb-topo',
            dangerouslySetInnerHTML: { __html: data.topology_svg },
          }));
      };

      const views = {
        board: renderBoard,
        tree: renderTree,
        topo: renderTopo,
      };

      // Tab body: a compact toolbar (view switcher + refresh) over the board.
      const toolbar = h('div', { className: 'dtb-toolbar' },
        h('div', { className: 'dtb-tabs', role: 'tablist' },
          ['board', 'tree', 'topo'].map(tab =>
            h('button', {
              key: tab, type: 'button', role: 'tab',
              className: 'dtb-tab', 'data-on': String(view === tab),
              'aria-selected': String(view === tab),
              onClick: () => setView(tab),
            }, t(`tab.${tab}`)))),
        h('span', { className: 'dtb-spacer' }),
        data !== null && stats.length > 0 ? h('span', { className: 'dtb-stats' }, stats) : null,
        h('button', {
          type: 'button', className: 'dtb-button', disabled: busy, onClick: reload,
        }, busy ? t('loading') : t('refresh')));

      const statusLine = () => {
        if (mode === 'connecting') return h('p', { className: 'dtb-hint', role: 'status' }, t('loading'));
        if (mode === 'empty') return h('p', { className: 'dtb-empty', role: 'status' }, notice ?? t('noData'));
        return null;
      };

      return h('div', { className: 'dtb-section' },
        toolbar,
        statusLine(),
        mode === 'remote' && errorText !== null
          ? h('p', { className: 'dtb-error', role: 'alert' }, errorText) : null,
        data === null
          ? null
          : h('div', null,
            h('div', { className: 'dtb-head' },
              h('p', { className: 'dtb-title' }, data.project ?? ''),
              h('p', { className: 'dtb-meta' },
                t('phase', { phase: data.phase_label ?? data.phase ?? '' }), ' ｜ ',
                t('plan', { version: data.plan_version ?? '' }), ' ｜ ',
                t('progress', { done: doneCount, total: totalCount }), ' ｜ ',
                t('generatedAt', { time: data.generated_at ?? '' })),
              h('div', { className: 'dtb-bar' }, h('i', { style: { width: `${barPercent}%` } }))),
            h('div', { className: 'dtb-body' }, (views[view] ?? views.board)())));
    }

    /** One board card: id, title, tier, parent chip, status-tinted background. */
    function TaskCard({ task, t }) {
      const bits = [
        task.tier_label ? t('tier', { tier: task.tier_label }) : null,
        task.review_round ? t('reviewRound', { n: task.review_round }) : null,
        task.parallel_group ? t('parallelGroup', { group: task.parallel_group }) : null,
        task.worker ?? null,
      ].filter(Boolean);
      return h('div', { className: `dtb-tcard dtb-s-${task.status ?? 'todo'}` },
        h('div', null,
          task.parent ? h('span', { className: 'dtb-pchip' }, task.parent) : null,
          h('b', null, task.id), ' ', task.title ?? ''),
        bits.length > 0 ? h('div', { className: 'dtb-sub' }, bits.join(' · ')) : null);
    }

    /**
     * One tree row, laid out as aligned columns: tier chip · id · title ·
     * status · dependency. A grid keeps every column on the same x position
     * across rows, which fixed-width flex items cannot do.
     */
    function TaskRow({ task, t }) {
      const deps = Array.isArray(task.depends_on) && task.depends_on.length > 0
        ? `← ${task.depends_on.join('、')}`
        : '';
      return h('div', { className: 'dtb-row-grid' },
        h('span', { className: `dtb-tier dtb-tier-${tierClass(task.tier)}` },
          task.tier_label ?? task.tier ?? ''),
        h('b', { className: 'dtb-row-id' }, task.id),
        h('span', { className: 'dtb-row-title' }, task.title ?? ' '),
        h('span', { className: 'dtb-row-status' }, statusPill(task)),
        deps.length > 0 ? h('span', { className: 'dtb-row-dep' }, deps) : h('span', { className: 'dtb-row-dep' }));
    }

    /** Collapsible parent-task subtree in the tree view. */
    function TreeGroup({ group, tasks, t, collapsed, toggleGroup }) {
      const children = tasks.filter(task => task.parent === group.id);
      const open = group.id in collapsed ? !collapsed[group.id] : true;
      const progress = group.progress ?? {};
      return h('div', { className: 'dtb-tree-group' },
        h('button', {
          type: 'button', className: 'dtb-group-head',
          onClick: () => toggleGroup(group.id),
          'aria-expanded': String(open),
        },
          h('span', { className: 'dtb-caret', 'aria-hidden': 'true' }, open ? '▾' : '▸'),
          h('b', null, `${group.id} ${group.title ?? ''}`),
          h('span', { className: 'dtb-sub' },
            t('stepProgress', { done: progress.done ?? 0, total: progress.total ?? children.length }), ' · ',
            group.status_label ?? '')),
        open && children.length > 0
          ? h('div', { className: 'dtb-subtree' },
              children.map(task => h(TaskRow, { key: task.id, task, t })))
          : null);
    }

    return {
      inject: ['slots', 'locale', 'remote', 'remote.workspaceFiles', 'sessions'],
      apply(ctx) {
        insertStyles();
        ctx.effect(() => ctx.locale.register(NS, { zh, en }), `${NS}: dictionaries`);
        const raw = ctx.locale.bind(NS);
        // 防抛壳：bind 在个别部署里对缺失 key 可能抛错；渲染期任何 locale
        // 异常都不应把整个 settings 面板变成空白。
        const t = (key, params) => {
          try {
            const value = raw(key, params);
            return typeof value === 'string' ? value : (key in zh ? zh[key] : key);
          } catch (_) {
            return key in zh ? zh[key] : key;
          }
        };

        // 渲染错误边界：组件树抛异常时显示错误信息而不是整片空白。
        class BoardErrorBoundary extends React.Component {
          constructor(props) { super(props); this.state = { error: null }; }
          static getDerivedStateFromError(error) { return { error }; }
          render() {
            if (this.state.error !== null) {
              const message = String(this.state.error?.message ?? this.state.error);
              return h('div', { className: 'dtb-section' },
                h('h2', { className: 'dtb-heading' }, 'dev-team 看板'),
                h('p', { className: 'dtb-error', role: 'alert' }, `渲染出错：${message}`),
                h('button', {
                  type: 'button', className: 'dtb-button', onClick: () => this.setState({ error: null }),
                }, '重试'));
            }
            return this.props.children;
          }
        }

        // The tab lives in the conversation header row next to Chat / Trajectory /
        // Context / Team. `inject` receives the ACTIVE session id, which authorizes
        // the workspaceFiles read — no need to hunt for a session elsewhere.
        ctx.slots.inject('conversation.view', () => ctx.slots.register({
          name: 'conversation.view',
          id: 'dev-team-board',
          order: 40,
          locale: NS,
          label: () => t('nav'),
          inject: sessionId => {
            let remoteFace, sessionsFace;
            try { remoteFace = ctx.remote } catch (_) { remoteFace = undefined }
            try { sessionsFace = ctx.sessions } catch (_) { sessionsFace = undefined }
            return { sessionId, remote: remoteFace, sessions: sessionsFace };
          },
        }, props => h(BoardErrorBoundary, null,
          h(DevTeamBoardSection, { ...props, t }))));
      },
    };
  },
});

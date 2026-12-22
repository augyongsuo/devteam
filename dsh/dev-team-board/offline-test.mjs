/**
 * Offline harness: run dev-team-board/client.js without a browser.
 *
 * It provides a minimal React runtime (createElement + hooks + Component) and a
 * minimal ctx (slots/locale/remote), then:
 *   1. executes the ModuleLoader registration,
 *   2. runs the plugin's apply(ctx),
 *   3. finds the settings.section renderer and invokes it,
 *   4. renders the returned element tree, running each function component once.
 *
 * Any exception is printed with its component path, which is what the browser
 * would swallow into a blank panel.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const clientPath = join(here, 'client.js');

/* ---------------- minimal React ---------------- */

let hooks = [];
let hookIndex = 0;
class Component {
  constructor(props) { this.props = props; this.state = {}; }
  setState(patch) { Object.assign(this.state, typeof patch === 'function' ? patch(this.state) : patch); }
}
const React = {
  Component,
  createElement: (type, props, ...children) => {
    const flat = children.flat(Infinity).filter(c => c !== null && c !== undefined && c !== false);
    const merged = { ...(props ?? {}) };
    // React puts children on props.children; the error boundary reads it.
    if (flat.length === 1) merged.children = flat[0];
    else if (flat.length > 1) merged.children = flat;
    return { $$el: true, type, props: merged, children: flat };
  },
  useState(initial) {
    const i = hookIndex++;
    if (!(i in hooks)) hooks[i] = { value: typeof initial === 'function' ? initial() : initial };
    const slot = hooks[i];
    return [slot.value, next => { slot.value = typeof next === 'function' ? next(slot.value) : next; }];
  },
  useRef(initial) {
    const i = hookIndex++;
    if (!(i in hooks)) hooks[i] = { value: { current: initial } };
    return hooks[i].value;
  },
  useCallback(fn) {
    const i = hookIndex++;
    if (!(i in hooks)) hooks[i] = { value: fn };
    return hooks[i].value;
  },
  useMemo(fn) {
    const i = hookIndex++;
    if (!(i in hooks)) hooks[i] = { value: fn() };
    return hooks[i].value;
  },
  useEffect(fn) {
    hookIndex++;              // record the slot; effects are not run here
    return undefined;
  },
  useId() { return 'id-' + (hookIndex++); },
  Fragment: Symbol('Fragment'),
};

/* ---------------- minimal window / loader ---------------- */

let registration = null;
globalThis.window = {
  __ModuleLoader__: { load: entry => { registration = entry; } },
  localStorage: { getItem: () => null, setItem: () => {} },
};
globalThis.document = {
  head: { appendChild: () => {} },
  createElement: () => ({ dataset: {}, style: {}, remove: () => {} }),
  querySelector: () => null,
};

const source = readFileSync(clientPath, 'utf8');
// The bundle is a plain script; evaluate it so window.__ModuleLoader__.load runs.
new Function('window', 'document', source)(globalThis.window, globalThis.document);
if (registration === null) throw new Error('ModuleLoader.load was not called');

/* ---------------- minimal ctx ---------------- */

const contributions = [];
const iconContributions = [];
const dictionary = {};
let dictionaryNs = null;

/*
 * Cordis refuses `ctx.<service>` reads from a plugin that did not declare that
 * service in its top-level `inject` array ("cannot get property X without
 * inject"). Model that here so a missing declaration fails the offline test
 * exactly as it fails in the browser.
 */
const declaredInject = [];
function guardedCtx(raw) {
  return new Proxy(raw, {
    get(target, key) {
      const value = target[key];
      if (typeof key === 'string' && key !== 'then' && value !== undefined) {
        const isService = key === 'remote' || key === 'slots' || key === 'locale' || key === 'sessions';
        if (isService && !declaredInject.includes(key)) {
          throw new Error(`cannot get property "${key}" without inject`);
        }
        // Namespaced Remote services: `remote.session`, `remote.workspaceFiles`.
        if (key === 'remote' && value !== null && typeof value === 'object') {
          return new Proxy(value, {
            get(remoteTarget, remoteKey) {
              const remoteValue = remoteTarget[remoteKey];
              if (typeof remoteKey === 'string' && remoteValue !== undefined) {
                const name = `remote.${remoteKey}`;
                if (!declaredInject.includes(name)) {
                  throw new Error(`cannot get property "${name}" without inject`);
                }
              }
              return remoteValue;
            },
          });
        }
      }
      return value;
    },
  });
}

const ctx = {
  effect(fn) { try { fn(); } catch (e) { console.error('effect threw:', e); } return () => {}; },
  on() {},
  logger: { warn: console.warn, info() {}, error: console.error },
  locale: {
    register(ns, dict) { dictionaryNs = ns; Object.assign(dictionary, dict.zh ?? {}); return () => {}; },
    bind(ns) {
      return (key, params) => {
        const template = dictionary[key];
        if (typeof template !== 'string') return key;
        if (params === undefined) return template;
        return template.replace(/\{(\w+)\}/g, (_m, name) => (name in params ? String(params[name]) : `{${name}}`));
      };
    },
  },
  remote: {
    workspaceFiles: {
      // Shape returned by the generated client: RemoteResult<WorkspaceFileText>.
      read: async (...args) => {
        if (args.length < 3) throw new Error('client api: workspaceFiles/read expected 3 business argument(s) plus an optional AbortSignal');
        const [sessionId, path] = args;
        return ({
        ok: true,
        value: { offset: 1, text: SAMPLE_BOARD_DATA, lines: 1, eof: true, absolutePath: path, version: 'v1' },
        });
      },
    },
  },
  // Client catalog service: ctx.sessions.list is a SnapshotStore whose read API
  // is getSnapshot() -> { value }, with value = { ids, byId, phase }.
  sessions: {
    list: {
      getSnapshot: () => ({
        value: {
          ids: ['session-00000000-0000-4000-8000-000000000001'],
          byId: { 'session-00000000-0000-4000-8000-000000000001': { id: 'session-00000000-0000-4000-8000-000000000001', blank: false, updatedAt: 1 } },
          phase: 'ready',
        },
      }),
    },
  },
  slots: {
    inject(_name, fn) { fn(); },
    register(options, renderer) {
      contributions.push({ options, renderer });
      return () => {};
    },
    subscribe() { return () => {}; },
    entries() { return contributions.map(c => c.options); },
    getVersion() { return 0; },
  },
};

/* ---------------- sample board data ---------------- */

const SAMPLE_BOARD_DATA = 'window.WF_DATA = ' + JSON.stringify({
  project: 'dryrun', plan_version: 1, phase: 'executing', phase_label: '执行中',
  generated_at: '2026-12-02T14:40:02+08:00',
  progress: { total: 3, todo: 2, done: 1, doing: 0, review: 0, rework: 0, interrupted: 0, blocked: 0, recheck: 0, need_perm: 0, skipped: 0 },
  steps: [
    { id: 'S1', title: '核心功能', goal: '能用', dispatch_reason: '总调度直管', progress: { total: 3, done: 1 },
      groups: [{ id: 'T02', title: 'CLI 与测试', goal: '入口和测试', status: 'todo', status_label: '待开始', progress: { total: 2, done: 0 }, children: ['T02-1', 'T02-2'] }] },
  ],
  groups: [{ id: 'T02', title: 'CLI 与测试', goal: '入口和测试', status: 'todo', status_label: '待开始', progress: { total: 2, done: 0 }, children: ['T02-1', 'T02-2'] }],
  tasks: [
    { id: 'T01', title: '实现 add', step: 'S1', parent: null, tier: 'light', tier_label: '轻', worker: 'dev-team-worker-light', status: 'done', status_label: '已完成', depends_on: [], acceptance: ['ok'], touches: ['calc.py'] },
    { id: 'T02-1', title: 'CLI 入口', step: 'S1', parent: 'T02', tier: 'light', tier_label: '轻', status: 'todo', status_label: '待开始', depends_on: [] },
    { id: 'T02-2', title: '单元测试', step: 'S1', parent: 'T02', tier: 'mid', tier_label: '中', status: 'todo', status_label: '待开始', depends_on: ['T02-1'] },
  ],
  sessions: [],
  topology_svg: '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>',
}) + ';\n';

/* ---------------- run ---------------- */

const plugin = registration.factory(name => {
  if (name === 'react') return React;
  throw new Error(`unexpected require(${name})`);
});
console.log('plugin exports:', Object.keys(plugin));
// Feed the real declaration into the guard before apply() runs.
for (const service of plugin.inject ?? []) declaredInject.push(service);
console.log('declared inject:', declaredInject.join(', '));

plugin.apply(guardedCtx(ctx));
console.log('contributions registered:', contributions.map(c => `${c.options.name}#${c.options.id}`));

const section = contributions.find(c => c.options.name === 'conversation.view');
if (section === undefined) throw new Error('conversation.view contribution missing');

/* Render the tree, one pass per function component. */
let rendered = 0;
const texts = [];
function render(node, path = 'root', depth = 0) {
  if (node === null || node === undefined || node === false) return null;
  if (typeof node === 'string' || typeof node === 'number') { texts.push(String(node)); return String(node); }
  if (Array.isArray(node)) return node.map((child, i) => render(child, `${path}[${i}]`, depth));
  if (node.$$el !== true) return node;

  const { type, props, children } = node;
  if (typeof type === 'function') {
    if (type.prototype && typeof type.prototype.render === 'function') {
      const instance = new type(props);
      try {
        rendered++;
        const out = instance.render();
        return render(out, `${path}<${type.name || 'Class'}>`, depth + 1);
      } catch (error) {
        const derive = type.getDerivedStateFromError;
        if (typeof derive === 'function') {
          Object.assign(instance.state, derive(error));
          return render(instance.render(), `${path}<${type.name || 'Class'}>(error)`, depth + 1);
        }
        throw error;
      }
    }
    hooks = [];
    hookIndex = 0;
    rendered++;
    const out = type({ ...props, children: children.length === 1 ? children[0] : children });
    return render(out, `${path}<${type.name || 'Anonymous'}>`, depth + 1);
  }
  // Host element (div/span/...): walk its children so text is collected.
  if (depth > 40) throw new Error(`render depth exceeded at ${path}`);
  for (const child of children) render(child, `${path}<${type}>`, depth + 1);
  return node;
}

console.log('--- rendering settings.section ---');
try {
  // conversation.view receives owner props (openView etc.); the plugin's own
  // `inject` callback supplies sessionId + remote + sessions, mirroring the host.
  const own = section.options.inject('session-00000000-0000-4000-8000-000000000001');
  const served = { ...own, openView: () => {}, viewRequest: null, completeViewRequest: () => {}, inspectCall: undefined };
  const tree = section.renderer(served);
  render(tree);
  console.log('render OK, components rendered:', rendered);
  console.log('text nodes collected:', texts.length);
  console.log('first 12 texts:', JSON.stringify(texts.slice(0, 12)));
  console.log('contains 看板:', texts.some(x => x.includes('看板')));
  console.log('contains 项目工作区路径:', texts.some(x => x.includes('项目工作区路径')));
} catch (error) {
  console.error('RENDER FAILED:', error && error.stack ? error.stack : error);
  process.exitCode = 1;
}

/* ---------------- data-path check ---------------- */

console.log('--- data path (sessions -> workspaceFiles.read -> parse) ---');
try {
  // Mirror pickSessionId's read of ctx.sessions.list.
  const snapshot = ctx.sessions.list.getSnapshot();
  const state = snapshot?.value;
  const ids = Array.isArray(state?.ids) ? state.ids : [];
  if (ids.length === 0) throw new Error('no session ids in the list snapshot');
  const sessionId = ids[0];
  console.log('picked sessionId:', sessionId);

  const response = await ctx.remote.workspaceFiles.read(sessionId, 'X:/.workflow/board-data.js', {});
  const text = response?.ok === true ? (response.value?.text ?? response.value) : null;
  if (typeof text !== 'string') throw new Error('read did not return text');

  // Same prefix/suffix stripping the plugin performs.
  const body = text.trim().replace(/^window\.WF_DATA\s*=\s*/, '').replace(/;\s*$/, '');
  const data = JSON.parse(body);
  console.log('parsed board data: project=', data.project, 'tasks=', data.tasks.length, 'steps=', data.steps.length);
  console.log('data path OK');
} catch (error) {
  console.error('DATA PATH FAILED:', error && error.stack ? error.stack : error);
  process.exitCode = 1;
}

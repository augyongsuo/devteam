#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dev-team 记账脚本：任务树、状态流转、存档提交、看板、体检、恢复、角色安装。

只用 Python 标准库。凡是会改动 .workflow/ 的命令，都先拿文件锁，再原子写入。
运行 `python wf.py --help` 看全部命令。
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

VERSION = "0.3.0-dsh"  # DSH 适配版：基于 zcode dev-team 0.2.1 移植
WF_DIR = ".workflow"

STATUS_LABEL = {
    "todo": "待开始",
    "interrupted": "被中断",
    "doing": "进行中",
    "review": "待审查",
    "rework": "打回修改",
    "blocked": "阻塞",
    "recheck": "待复核",
    "need_perm": "等权限",
    "done": "已完成",
    "skipped": "已跳过",
}
STATUS_ORDER = list(STATUS_LABEL)
# 占着"执行位置"的状态：有任务处于这些状态时，别的没声明并行的小步骤不能开工
ACTIVE = ("doing", "review", "rework", "recheck")
# 算作"前置已满足"的状态
SETTLED = ("done", "skipped")
# 还没开始做、前置满足了就可以 start 的状态
FRESH = ("todo", "interrupted")
# 可以被 start 的全部状态
STARTABLE = ("todo", "interrupted", "rework", "need_perm", "doing")
TIER_LABEL = {"light": "轻", "mid": "中", "heavy": "重"}
PHASE_LABEL = {
    "planning": "规划中",
    "executing": "执行中",
    "replanning": "改计划中",
    "stopping": "停止中",
    "paused": "已暂停",
    "done": "已收尾",
}
PHASES = list(PHASE_LABEL)
DEFAULT_CONFIG = {
    "max_parallel": 3,  # 同时在干活的 worker 上限，也是并行组的人数上限
    "commit": "auto",  # auto：小步骤通过后自动提交；none：不提交
    "direct_max_tasks": 4,  # 大步骤里由总调度直管的小步骤不超过它，才不需要牵头对话
    "direct_max_width": 2,  # 直管小步骤的最大并行宽度不超过它，才不需要牵头对话
    "manager_direct_budget": 12,  # 总调度直管的小步骤合计上限
    "max_rejects": 2,  # 同一个小步骤被打回超过这么多次，就停下来等用户裁决
    "heavy_ratio_strict": 0.25,  # 重任务占比超过它，才进入严格审核
    "stop_grace_minutes": 15,  # 收尾停止时，worker 超过这么久还没停就强制停
    "critical_wait_minutes": 10,  # 立即停止时，自称"在不可中断操作中间"的 worker 最多等多久
}
# 模型配置照 zcode 原版（coding 套餐）走，provider 统一为 DSH 的 qoder 路由：
#   flash    DeepSeek-Flash（qoder id: dfmodel，efforts: low/high/max）。轻档 worker 用它；中档 worker 用 GLM-5.3-Flash（gfmodel）
#   standard GLM-5.3（qoder id: gmodel，efforts: low/high/max）。重任务、两位审查员、牵头对话用它
#   strong   GLM-5.4（qoder id: gmodel_latest）。子 agent 不用它；规划师这类独立会话由用户自己选
# 模型清单见 qoder-connect 目录：gmodel/gfmodel/gmodel_latest/dmodel/dfmodel/jmodel/qfmodel/kmodel/mmodel 等。
PLANS = {
    "coding": {"provider": "qoder", "strong": "gmodel_latest", "standard": "gmodel", "flash": "gfmodel", "light": "dfmodel"},
    # 2026-12-15 用户指定：planner/manager 手动选，其余角色统一 DeepSeek 官方 v4.1-Flash，
    # 思考强度按难度取 low/high/max（轻=low、中=high、中-深度=max、重=max；审查 high、牵头 low）。
    "deepseek-flash": {"provider": "deepseek-official", "strong": "deepseek-flash", "standard": "deepseek-flash",
                       "flash": "deepseek-flash", "light": "deepseek-flash",
                       "efforts": {"light": "low", "mid": "high", "mid_max": "max", "heavy": "max",
                                   "review": "high", "lead": "low"}},
}
# 换模型就改这里或加新套餐；wf.py models 会打印当前档位。
MODEL_LABELS = {"gmodel": "GLM-5.3", "gfmodel": "GLM-5.3-Flash", "gmodel_latest": "GLM-5.4",
                "dmodel": "DeepSeek-V4-Pro", "dfmodel": "DeepSeek-Flash", "jmodel": "Step-5",
                "qfmodel": "Qwen3.8-Flash", "qmodel_latest": "Qwen4-Max", "kmodel": "Kimi-K2.8-Preview",
                "kmodel_latest": "Kimi-K3.1-Pro", "mmodel": "MiniMax-M3.1-Flash",
                "deepseek-flash": "DeepSeek-V4.1-Flash"}
# 牵头对话（worker 的总调度）不干活只调度：用中间那一档（standard）、最低思考强度（zcode 原配置）
LEAD_THOUGHT_LEVEL = "low"
ROLE_FILES = [
    "auditor.md",
    "worker-light.md",
    "worker-mid.md",
    "worker-mid-max.md",
    "worker-heavy.md",
    "debugger.md",
]


def worker_role(task: dict) -> str:
    """这个任务该派哪种 worker。
    轻 → Flash 低强度；中 → Flash 高强度，计划里写了 effort: max 的用 max 档；重 → GLM-5.3 高强度。"""
    tier = task.get("tier")
    if tier == "light":
        return "dev-team-worker-light"
    if tier == "heavy":
        return "dev-team-worker-heavy"
    if task.get("effort") == "max":
        return "dev-team-worker-mid-max"
    return "dev-team-worker-mid"


def lead_model_id(plan_key: str) -> str:
    """开牵头子 agent 时传给 subagent 工具的模型路由与思考强度（zcode：standard 档、low）。"""
    plan = PLANS[plan_key]
    effort = plan.get("efforts", {}).get("lead", LEAD_THOUGHT_LEVEL)
    return f"{plan['provider']}/{plan['standard']} (reasoning_effort: {effort})"
ROLE_MARKER_RE = re.compile(r"<!--\s*dev-team-role\s+v([\d.]+)(?:\s+plan=(\w+))?\s*-->")
STEP_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
CHILD_ID_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]{0,31})-([0-9]{1,3})$")
STEP_COLORS = ["#2563eb", "#16a34a", "#d97706", "#7c3aed", "#0891b2", "#db2777", "#65a30d", "#ea580c"]
SPEC_KEYS = ("step", "title", "tier", "goal", "acceptance", "touches", "depends_on", "parallel_group")
BLOCK_RES = {
    "report": re.compile(r"```(?:json\s+)?wf-report[ \t]*\r?\n(.*?)```", re.S),
    "review": re.compile(r"```(?:json\s+)?wf-review[ \t]*\r?\n(.*?)```", re.S),
    "audit": re.compile(r"```(?:json\s+)?wf-audit[ \t]*\r?\n(.*?)```", re.S),
}

# ---------- 权限模型 ----------
# 任务书"权限"一节的固定类别。worker 按这一节自我约束；超出就先申请。
PERM_FIXED = {
    "network": {"label": "联网", "type": "enum", "values": ["none", "install", "full"]},
    "outside_read": {"label": "读工作区外", "type": "paths"},
    "outside_write": {"label": "写工作区外", "type": "paths"},
    "local_heavy": {"label": "本机高影响操作", "type": "enumlist", "values": ["db-migrate", "docker", "ports", "services", "system-config"]},
    "external": {"label": "对外或不可逆", "type": "enumlist", "values": ["git-push", "deploy", "delete-files", "paid-api"]},
    "credentials": {"label": "凭据", "type": "names"},
}
PERM_LIST_KEYS = ("outside_read", "outside_write", "local_heavy", "external", "credentials")
PERM_VALUE_LABEL = {
    "none": "不联网",
    "install": "只装依赖",
    "full": "任意联网",
    "db-migrate": "数据库迁移",
    "docker": "Docker",
    "ports": "开端口",
    "services": "起服务",
    "system-config": "改系统配置",
    "git-push": "git 推送",
    "deploy": "部署",
    "delete-files": "删文件",
    "paid-api": "付费接口",
}
NET_RANK = {"none": 0, "install": 1, "full": 2}
# 运行中 worker 申请权限时，用这个键判断谁可以批
PERM_APPROVE_KEY = {
    "network": "network-{value}",
    "outside_read": "outside-read",
    "outside_write": "outside-write",
    "local_heavy": "local-heavy",
    "external": "external",
    "credentials": "credentials",
}
# .workflow/permissions.json 的默认内容（init 时写入，用户随时可改）
DEFAULT_PERMISSIONS = {
    "defaults": {
        "network": "none",
        "outside_read": [],
        "outside_write": [],
        "local_heavy": [],
        "external": [],
        "credentials": [],
        "custom": {},
        "rules": [],
    },
    "manager_may_approve": ["network-install", "network-full", "outside-read", "local-heavy"],
    "always_ask_user": ["outside-write", "external", "credentials"],
    "custom_categories": {},
}

SKILL_DIR = Path(__file__).resolve().parent.parent
JSON_MODE = False


class UserError(Exception):
    def __init__(self, message: str, data: dict | None = None):
        super().__init__(message)
        self.message = message
        self.data = data or {}


def say(*parts) -> None:
    if not JSON_MODE:
        print(*parts)


# ---------- 基础工具 ----------


def _setup_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def ts() -> str:
    dt = datetime.now().astimezone()
    off = dt.strftime("%z")
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + f"{off[:3]}:{off[3:]}"


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


def minutes_since(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        return max(0.0, (datetime.now().astimezone() - parse_ts(value)).total_seconds() / 60)
    except (ValueError, TypeError):
        return 0.0


def natkey(text: str) -> list:
    return [(0, int(p)) if p.isdigit() else (1, p.lower()) for p in re.split(r"(\d+)", str(text))]


def read_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def atomic_write(path: Path, content: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    for _ in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, path)


def read_json(path: Path):
    try:
        return json.loads(read_text(path))
    except FileNotFoundError:
        raise UserError(f"找不到文件：{path}")
    except ValueError as exc:
        raise UserError(f"文件不是合法的 JSON：{path}（{exc}）")


def dump_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def norm_path(p) -> str:
    s = str(p).strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.rstrip("/")


def paths_overlap(a: str, b: str) -> bool:
    """两个路径是否指向同一个东西，或一个是另一个的上级目录。"""
    sa = a.split("/")
    sb = b.split("/")
    n = min(len(sa), len(sb))
    return sa[:n] == sb[:n]


def spec_hash(task: dict) -> str:
    payload = {k: task.get(k) for k in SPEC_KEYS}
    for key in ("acceptance", "touches"):
        payload[key] = [norm_path(x) if key == "touches" else str(x) for x in (payload[key] or [])]
    payload["depends_on"] = sorted(payload["depends_on"] or [], key=natkey)
    payload["touches"] = sorted(payload["touches"])
    return hashlib.sha1(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[\n,，;；]+", value)
        return [p.strip() for p in parts if p.strip()]
    if isinstance(value, list):
        out = []
        for item in value:
            out.extend(as_list(item))
        return out
    return [str(value)]


class Lock:
    """.workflow/.lock：同一时刻只允许一个记账操作。残留超过两分钟的锁视为死锁，自动清掉。"""

    def __init__(self, wf: Path):
        self.path = wf / ".lock"

    def __enter__(self):
        deadline = time.time() + 15
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"{os.getpid()} {ts()}".encode("utf-8"))
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    continue
                if age > 120:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    continue
                if time.time() > deadline:
                    raise UserError(
                        "拿不到 .workflow/.lock：另一个记账操作还在进行，或者锁文件残留。"
                        "确认没有别的操作在跑以后，删掉 .workflow/.lock 再试。"
                    )
                time.sleep(0.1)

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except OSError:
            pass


# ---------- 项目 ----------


def find_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    cur = Path.cwd().resolve()
    for d in [cur, *cur.parents]:
        if (d / WF_DIR).is_dir():
            return d
    # DSH 适配：没有 ZCODE_PROJECT_DIR 环境变量；项目根就是会话工作区（cwd）。
    env = None
    if env and (Path(env) / WF_DIR).is_dir():
        return Path(env).resolve()
    raise UserError(f"找不到 {WF_DIR}/。请在项目目录里运行，或用 --root 指定项目目录。")


def load_policy(wf: Path) -> dict:
    """读 .workflow/permissions.json，和默认值合并。文件不在或个别字段不合法时用默认值。"""
    path = wf / "permissions.json"
    raw = {}
    if path.exists():
        try:
            loaded = read_json(path)
            if isinstance(loaded, dict):
                raw = loaded
        except UserError:
            raw = {}
    policy = copy.deepcopy(DEFAULT_PERMISSIONS)
    rd = raw.get("defaults") if isinstance(raw.get("defaults"), dict) else {}
    net = rd.get("network")
    if net in PERM_FIXED["network"]["values"]:
        policy["defaults"]["network"] = net
    for key in PERM_LIST_KEYS + ("rules",):
        vals = as_list(rd.get(key))
        if vals:
            policy["defaults"][key] = vals
    if isinstance(rd.get("custom"), dict):
        policy["defaults"]["custom"] = dict(rd["custom"])
    policy["manager_may_approve"] = as_list(raw.get("manager_may_approve")) or policy["manager_may_approve"]
    policy["always_ask_user"] = as_list(raw.get("always_ask_user")) or policy["always_ask_user"]
    customs = raw.get("custom_categories")
    if isinstance(customs, dict):
        for name, spec in customs.items():
            name = str(name)
            if isinstance(spec, str):
                policy["custom_categories"][name] = {"label": spec, "approver": "user"}
            elif isinstance(spec, dict):
                policy["custom_categories"][name] = {"label": str(spec.get("label") or name), "approver": spec.get("approver", "user")}
            else:
                policy["custom_categories"][name] = {"label": name, "approver": "user"}
    return policy


class Project:
    def __init__(self, root: Path):
        self.root = root
        self.wf = root / WF_DIR
        if not self.wf.is_dir():
            raise UserError(f"{root} 下没有 {WF_DIR}/，先运行 init。")
        self.cfg = {**DEFAULT_CONFIG, **read_json(self.wf / "config.json")}
        self.policy = load_policy(self.wf)

    # -- 路径 --
    @property
    def tasks_json(self) -> Path:
        return self.wf / "tasks.json"

    @property
    def sessions_json(self) -> Path:
        return self.wf / "sessions.json"

    @property
    def journal(self) -> Path:
        return self.wf / "journal.jsonl"

    @property
    def plans(self) -> Path:
        return self.wf / "plans"

    @property
    def task_docs(self) -> Path:
        return self.wf / "tasks"

    def brief(self, tid: str) -> Path:
        return self.task_docs / f"{tid}-brief.md"

    def report(self, tid: str) -> Path:
        return self.task_docs / f"{tid}-report.md"

    def review(self, tid: str, rnd: int) -> Path:
        return self.task_docs / f"{tid}-review-r{rnd}.md"

    # -- 读写 --
    def load(self) -> dict:
        data = read_json(self.tasks_json)
        data.setdefault("steps", [])
        data.setdefault("tasks", [])
        data.setdefault("phase", "planning")
        data.setdefault("plan_version", 0)
        data.setdefault("project", self.root.name)
        data.setdefault("plan_change", None)
        data.setdefault("stop", None)
        data.setdefault("resume_phase", None)
        for t in data["tasks"]:
            t.setdefault("kind", "leaf")
        ids = {t["id"] for t in data["tasks"]}
        for t in data["tasks"]:
            # 旧版本存的任务没有展开后的依赖，补上
            if t.get("kind", "leaf") == "leaf" and t.get("deps_expanded") is None:
                t["deps_expanded"] = sorted([d for d in t.get("depends_on", []) if d in ids], key=natkey)
        sync_groups(data)
        return data

    def save(self, data: dict) -> None:
        atomic_write(self.tasks_json, dump_json(data))

    def load_sessions(self) -> list:
        try:
            return read_json(self.sessions_json).get("sessions", [])
        except UserError:
            return []

    def save_sessions(self, sessions: list) -> None:
        atomic_write(self.sessions_json, dump_json({"sessions": sessions}))

    def log(self, actor: str, action: str, **fields) -> None:
        entry = {"at": ts(), "actor": actor, "action": action}
        entry.update(fields)
        with open(self.journal, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def journal_entries(self) -> list:
        out = []
        if self.journal.exists():
            for line in read_text(self.journal).splitlines():
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        return out


def actor_of(prj: Project, explicit: str | None) -> dict:
    sid = explicit or os.environ.get("DSH_SESSION_ID") or ""
    role, step, group = "unknown", None, None
    if sid:
        for s in prj.load_sessions():
            if s.get("id") == sid:
                role, step, group = s.get("role", "unknown"), s.get("step"), s.get("group")
                break
    label = f"{role}{'(' + str(step) + ('/' + str(group) if group else '') + ')' if step else ''} {sid}".strip()
    return {"id": sid, "role": role if sid else "unregistered", "step": step, "group": group, "label": label}


def require_role(actor: dict, *roles: str) -> None:
    if actor["role"] not in roles:
        names = "、".join(roles)
        raise UserError(
            f"这个命令只允许 {names} 运行，当前对话登记的角色是 {actor['role']}。"
            "角色不对就到此为止，把这件事告诉派发你的对话。"
        )


def git(prj: Project, *args: str):
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(prj.root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return None


def in_git(prj: Project) -> bool:
    r = git(prj, "rev-parse", "--is-inside-work-tree")
    return bool(r is not None and r.returncode == 0 and r.stdout.strip() == "true")


def git_dirty(prj: Project, *paths: str) -> list:
    r = git(prj, "status", "--porcelain", "--", *(paths or ["."]))
    if r is None or r.returncode != 0:
        return []
    return [line[3:] for line in r.stdout.splitlines() if line.strip()]


# ---------- 任务树的通用概念 ----------


def leaves_of(tasks: list) -> list:
    return [t for t in tasks if t.get("kind", "leaf") == "leaf"]


def groups_of_tree(tasks: list) -> list:
    return [t for t in tasks if t.get("kind") == "group"]


def parallel_groups(tasks: list) -> dict:
    """并行组：{组名: [成员]}。只有叶子任务才会进并行组。"""
    out, seen = {}, set()
    for t in leaves_of(tasks):
        g = t.get("parallel_group")
        if g and g not in seen:
            seen.add(g)
            out[g] = [x for x in tasks if x.get("parallel_group") == g and x.get("kind", "leaf") == "leaf"]
    return out


def sync_groups(data: dict) -> None:
    """父任务的状态由子任务推导：全部完成才算完成。"""
    by = {t["id"]: t for t in data["tasks"]}
    for g in data["tasks"]:
        if g.get("kind") != "group":
            continue
        kids = [by[c] for c in g.get("children", []) if c in by]
        if not kids:
            g["status"] = "todo"
            continue
        if all(k["status"] in SETTLED for k in kids):
            g["status"] = "done"
            g["finished_at"] = g.get("finished_at") or max((k.get("finished_at") or ts()) for k in kids)
        elif any(k["status"] in ACTIVE + ("need_perm", "done") for k in kids):
            g["status"] = "doing"
        else:
            g["status"] = "todo"
        g["reject_count"] = sum(k.get("reject_count", 0) for k in kids)


def unit_of(task: dict, dispatch: dict) -> tuple:
    """这个任务归谁派发：("group", 父任务编号) / ("step", 大步骤编号) / ("direct", 大步骤编号)。"""
    if task.get("parent"):
        return ("group", task["parent"])
    if dispatch.get(task["step"]) == "lead":
        return ("step", task["step"])
    return ("direct", task["step"])


def unit_label(task: dict, dispatch: dict) -> str:
    kind, key = unit_of(task, dispatch)
    if kind == "group":
        return f"父任务 {key} 的牵头对话"
    if kind == "step":
        return f"大步骤 {key} 的牵头对话"
    return "总调度"


# ---------- 权限：规范化、合并、判定 ----------


def norm_perms(raw, tid: str, policy: dict, err) -> dict:
    """把任务书里的 permissions 规范化。不合法的地方通过 err 回调报错。"""
    out = {
        "network": None,
        "outside_read": [],
        "outside_write": [],
        "local_heavy": [],
        "external": [],
        "credentials": [],
        "custom": {},
        "rules": [],
        "notes": "",
    }
    if raw in (None, {}):
        return out
    if not isinstance(raw, dict):
        err("E30", f"{tid} 的 permissions 必须是一个对象")
        return out
    known = [*PERM_FIXED, "custom", "rules", "notes"]
    for key in raw:
        if key not in known:
            err(
                "E30",
                f"{tid} 的 permissions 里有不认识的类别「{key}」。可用：{'、'.join(PERM_FIXED)}、custom、rules、notes。"
                "要用自定义类别，先在 .workflow/permissions.json 的 custom_categories 里登记",
            )
    net = raw.get("network")
    if net is not None:
        if net not in PERM_FIXED["network"]["values"]:
            err("E31", f"{tid} 的 network 只能是 none、install、full，现在写的是「{net}」")
        else:
            out["network"] = net
    for key in ("outside_read", "outside_write", "credentials"):
        for v in as_list(raw.get(key)):
            out[key].append(norm_path(v) if key != "credentials" else str(v).strip())
    for key in ("local_heavy", "external"):
        for v in as_list(raw.get(key)):
            if v not in PERM_FIXED[key]["values"]:
                err(
                    "E32",
                    f"{tid} 的 {PERM_FIXED[key]['label']}里「{v}」不是可用取值。可用："
                    + "、".join(f"{x}（{PERM_VALUE_LABEL[x]}）" for x in PERM_FIXED[key]["values"]),
                )
            else:
                out[key].append(v)
    cust = raw.get("custom") or {}
    if not isinstance(cust, dict):
        err("E30", f"{tid} 的 permissions.custom 必须是一个对象")
    else:
        for name, note in cust.items():
            name = str(name)
            if name not in policy["custom_categories"]:
                err(
                    "E33",
                    f"{tid} 用到了没登记的自定义权限类别「{name}」。先在 .workflow/permissions.json 的 custom_categories 里登记",
                )
            else:
                label = policy["custom_categories"][name].get("label", name)
                out["custom"][name] = note.strip() if isinstance(note, str) and note.strip() else label
    out["rules"] = [str(x).strip() for x in as_list(raw.get("rules"))]
    out["notes"] = str(raw.get("notes") or "").strip()
    return out


def merge_perms(base: dict, extra: dict) -> dict:
    """项目默认 + 任务说明 = 这个任务的许可。列表取并集，联网取更宽的一档。"""
    out = {}
    for k, v in base.items():
        out[k] = list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v
    extra = extra or {}
    net = extra.get("network")
    if net:
        cur = out.get("network") or "none"
        out["network"] = net if NET_RANK[net] > NET_RANK.get(cur, 0) else cur
    for key in PERM_LIST_KEYS + ("rules",):
        for v in extra.get(key) or []:
            if v not in out.setdefault(key, []):
                out[key].append(v)
    out.setdefault("custom", {}).update(extra.get("custom") or {})
    if extra.get("notes"):
        out["notes"] = extra["notes"]
    return out


def eff_perms(task: dict, policy: dict) -> dict:
    eff = merge_perms(policy["defaults"], task.get("permissions") or {})
    for grant in task.get("grants") or []:
        for item in grant.get("items") or []:
            add_perm_item(eff, item)
    return eff


def add_perm_item(eff: dict, item: dict) -> None:
    """把一条已批准的申请（{category, value}）并进许可。"""
    cat, value = item.get("category"), item.get("value")
    if cat == "network" and value in NET_RANK:
        if NET_RANK[value] > NET_RANK.get(eff.get("network") or "none", 0):
            eff["network"] = value
    elif cat in ("outside_read", "outside_write", "credentials") and value:
        if value not in eff[cat]:
            eff[cat].append(value)
    elif cat in ("local_heavy", "external") and value:
        if value not in eff[cat]:
            eff[cat].append(value)
    elif cat and cat.startswith("custom:"):
        name = cat.split(":", 1)[1]
        eff.setdefault("custom", {})[name] = item.get("what") or name


def perm_lines(eff: dict) -> list:
    """把许可写成人能读的几行，原样抄进任务书的"权限"一节。"""
    L = []
    net = eff.get("network") or "none"
    L.append(f"联网：{PERM_VALUE_LABEL.get(net, net)}")
    for key in ("outside_read", "outside_write", "local_heavy", "external", "credentials"):
        vals = eff.get(key) or []
        if vals:
            shown = "、".join(PERM_VALUE_LABEL.get(v, v) for v in vals)
            L.append(f"{PERM_FIXED[key]['label']}：{shown}")
    for name, note in (eff.get("custom") or {}).items():
        L.append(f"{note if note != name else name}")
    rules = [r for r in (eff.get("rules") or []) if r]
    if rules:
        L.append("补充规则：" + "；".join(rules))
    if len(L) == 1 and net == "none":
        L = ["只做工作区内的常规开发操作（不联网，不碰工作区外的东西）"]
    return L


def perm_footer() -> str:
    return "以上之外的一律不做。确实需要时不要自己先试：把要什么、为什么写进交付报告（status 写 need_permission），结束这一轮，等派发方批准。"


def approver_for(category: str | None, value: str | None, policy: dict) -> str:
    """这条申请谁可以批：manager 还是必须问用户。"""
    if not category:
        return "user"
    if category == "custom":
        category = f"custom:{value or ''}"
    if category.startswith("custom:"):
        name = category.split(":", 1)[1]
        spec = policy["custom_categories"].get(name) or {}
        return "manager" if spec.get("approver") == "manager" else "user"
    if category not in PERM_APPROVE_KEY:
        return "user"
    key = PERM_APPROVE_KEY[category].format(value=value or "")
    if key in policy["always_ask_user"]:
        return "user"
    if key in policy["manager_may_approve"]:
        return "manager"
    return "user"


def perm_covers(eff: dict, item: dict) -> bool:
    """worker 报告"用到了"的这条权限，在不在许可范围内。"""
    cat, value = item.get("category"), str(item.get("value") or "").strip()
    if not cat:
        return True
    if cat == "network":
        return NET_RANK.get(value, 99) <= NET_RANK.get(eff.get("network") or "none", 0)
    if cat.startswith("custom:"):
        return cat.split(":", 1)[1] in (eff.get("custom") or {})
    if cat in ("outside_read", "outside_write"):
        if not value:
            return bool(eff.get(cat))
        return any(value == p or paths_overlap(value, p) for p in eff.get(cat) or [])
    if cat in eff:
        return (not value) or value in eff.get(cat) or bool(eff.get(cat))
    return False


# ---------- 拓扑校验 ----------


def compute_layers(tasks: list):
    """按最长依赖链算每个叶子任务的"波次"。有循环时返回 (None, 牵涉其中的编号)。"""
    ids = {t["id"] for t in tasks}
    deps = {}
    for t in tasks:
        refs = t.get("deps_expanded") if t.get("deps_expanded") is not None else t.get("depends_on", [])
        deps[t["id"]] = sorted({d for d in refs if d in ids and d != t["id"]}, key=natkey)
    indeg = {i: len(ds) for i, ds in deps.items()}
    dependents = defaultdict(list)
    for i, ds in deps.items():
        for d in ds:
            dependents[d].append(i)
    layer = {}
    queue = sorted([i for i, n in indeg.items() if n == 0], key=natkey)
    while queue:
        i = queue.pop(0)
        layer[i] = max([layer[d] + 1 for d in deps[i]] or [0])
        for c in sorted(dependents[i], key=natkey):
            indeg[c] -= 1
            if indeg[c] == 0:
                queue.append(c)
    if len(layer) != len(tasks):
        return None, sorted([i for i, n in indeg.items() if n > 0], key=natkey)
    return layer, []


def apply_dispatch(steps: list, leaves: list, cfg: dict, warnings=None) -> list:
    """决定每个大步骤里由总调度直管的部分，要不要整体交给一个牵头对话。

    父任务永远由各自的牵头对话负责，不在这里决定。这里只看"直属小步骤"。
    """
    warnings = warnings if warnings is not None else []
    by_step = defaultdict(list)
    for t in leaves:
        by_step[t["step"]].append(t)
    has_group = {t["step"] for t in leaves if t.get("parent")}
    decided = []
    for s in steps:
        direct = [t for t in by_step.get(s["id"], []) if not t.get("parent")]
        n = len(direct)
        widths = Counter(t["parallel_group"] for t in direct if t.get("parallel_group"))
        w = max(widths.values()) if widths else 0
        manual = s.get("dispatch")
        ng = len({t["parent"] for t in by_step.get(s["id"], []) if t.get("parent")})
        if s["id"] in has_group:
            if manual == "lead":
                warnings.append({"code": "W05", "message": f"大步骤 {s['id']} 里有父任务，不能再整体交给一个牵头对话（dispatch: lead 会被忽略）"})
            decided.append([s, "direct", "auto", f"含 {ng} 个父任务，每个父任务由各自的牵头对话负责；其余 {n} 个直属小步骤由总调度直管"])
        elif manual in ("lead", "direct"):
            decided.append([s, manual, "manual", str(s.get("dispatch_reason") or "").strip()])
        elif n <= cfg["direct_max_tasks"] and w <= cfg["direct_max_width"]:
            decided.append([s, "direct", "auto", f"直属小步骤 {n} 个、" + (f"最大并行宽度 {w}" if w else "没有并行组") + "，都在直管范围内"])
        else:
            why = []
            if n > cfg["direct_max_tasks"]:
                why.append(f"小步骤 {n} 个，超过 {cfg['direct_max_tasks']}")
            if w > cfg["direct_max_width"]:
                why.append(f"并行宽度 {w}，超过 {cfg['direct_max_width']}")
            decided.append([s, "lead", "auto", "；".join(why) + "（没有父任务可拆，整个大步骤交给一个牵头对话）"])

    budget = cfg["manager_direct_budget"]
    total = sum(len([t for t in by_step[d[0]["id"]] if not t.get("parent")]) for d in decided if d[1] == "direct")
    while total > budget:
        candidates = [d for d in decided if d[1] == "direct" and d[2] == "auto" and d[0]["id"] not in has_group]
        if not candidates:
            if total > budget:
                warnings.append(
                    {
                        "code": "W04",
                        "message": f"总调度直管的小步骤合计 {total} 个，超过 {budget} 个。建议把相关的小步骤归成父任务，让牵头对话分担",
                    }
                )
            break
        biggest = max(candidates, key=lambda d: (len([t for t in by_step[d[0]["id"]] if not t.get("parent")]), natkey(d[0]["id"])))
        n = len([t for t in by_step[biggest[0]["id"]] if not t.get("parent")])
        biggest[1:3] = ["lead", "cap"]
        biggest[3] = f"直管的小步骤合计超过 {budget} 个，这个大步骤任务最多（{n} 个），改为牵头"
        total = sum(len([t for t in by_step[d[0]["id"]] if not t.get("parent")]) for d in decided if d[1] == "direct")
    return [
        {
            "id": s["id"],
            "title": str(s.get("title", "")).strip(),
            "goal": str(s.get("goal", "") or "").strip(),
            "dispatch": d,
            "dispatch_source": src,
            "dispatch_reason": reason,
        }
        for s, d, src, reason in decided
    ]


def validate_plan(plan, cfg: dict, policy: dict):
    """校验 planner 写的任务树。返回 (错误, 提醒, 附带数据)。"""
    errors, warnings = [], []

    def err(code, msg):
        errors.append({"code": code, "message": msg})

    def warn(code, msg):
        warnings.append({"code": code, "message": msg})

    if not isinstance(plan, dict):
        return [{"code": "E00", "message": "计划文件最外层必须是一个 JSON 对象"}], [], {}
    steps = plan.get("steps")
    tasks = plan.get("tasks")
    if not isinstance(steps, list) or not steps:
        err("E00", "steps 必须是非空数组")
        steps = []
    if not isinstance(tasks, list) or not tasks:
        err("E00", "tasks 必须是非空数组")
        tasks = []
    step_ids = {}
    for s in steps:
        if not isinstance(s, dict) or not isinstance(s.get("id"), str) or not STEP_ID_RE.match(s["id"]):
            err("E01", f"大步骤的编号不合法：{json.dumps(s, ensure_ascii=False)[:80]}")
            continue
        if s["id"] in step_ids:
            err("E01", f"大步骤编号重复：{s['id']}")
            continue
        if not str(s.get("title", "")).strip():
            err("E11", f"大步骤 {s['id']} 缺少标题")
        if s.get("dispatch") not in (None, "lead", "direct"):
            err("E10", f"大步骤 {s['id']} 的 dispatch 只能是 lead、direct 或不写")
        elif s.get("dispatch") and not str(s.get("dispatch_reason", "") or "").strip():
            err("E10", f"大步骤 {s['id']} 手动指定了派发方式，必须在 dispatch_reason 里写明理由")
        step_ids[s["id"]] = s
    task_ids, raw_groups, raw_leaves = {}, {}, []
    for t in tasks:
        if not isinstance(t, dict):
            err("E01", f"小步骤不是对象：{json.dumps(t, ensure_ascii=False)[:80]}")
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or not (STEP_ID_RE.match(tid) or CHILD_ID_RE.match(tid)):
            if isinstance(tid, str) and tid.count("-") >= 2:
                err("E20", f"编号「{tid}」不合法：父任务只拆一层，写成 T02-1，不要 T02-1-1")
            else:
                err("E01", f"小步骤编号不合法：{json.dumps(t, ensure_ascii=False)[:80]}（字母开头，只用字母、数字、下划线；子任务写成 T02-1）")
            continue
        if tid in task_ids:
            err("E01", f"编号重复：{tid}")
            continue
        task_ids[tid] = t
        if t.get("group") is True or t.get("kind") == "group":
            raw_groups[tid] = t
            if CHILD_ID_RE.match(tid):
                err("E20", f"父任务 {tid} 的编号不能带 -数字")
            if not str(t.get("title", "")).strip():
                err("E11", f"父任务 {tid} 缺少标题")
            for bad in ("tier", "acceptance", "touches", "parallel_group", "permissions", "interrupt"):
                if t.get(bad) not in (None, [], {}, ""):
                    err("E21", f"父任务 {tid} 自己不带 {bad}，这些写在它的子任务上")
            if not isinstance(t.get("depends_on", []), list):
                err("E03", f"父任务 {tid} 的 depends_on 必须是数组")
        else:
            raw_leaves.append((tid, t))
    clean = []
    for tid, t in raw_leaves:
        m = CHILD_ID_RE.match(tid)
        parent = m.group(1) if m else None
        if parent and parent not in raw_groups:
            err("E22", f"{tid} 是子任务，但找不到它的父任务 {parent}（父任务要单独写一条：id 为 {parent}、group 为 true、带标题）")
        step = t.get("step")
        if step is None and parent and parent in raw_groups:
            step = raw_groups[parent].get("step")
        if step not in step_ids:
            err("E02", f"{tid} 的 step（所属大步骤）不存在：{step}")
        if not str(t.get("title", "")).strip():
            err("E11", f"{tid} 缺少标题")
        if not str(t.get("goal", "") or "").strip():
            err("E11", f"{tid} 缺少目标说明（goal）")
        if t.get("tier") not in TIER_LABEL:
            err("E09", f"{tid} 的难度（tier）只能是 light、mid、heavy")
        if not as_list(t.get("acceptance")):
            err("E11", f"{tid} 缺少验收标准（acceptance），至少一条")
        if not isinstance(t.get("depends_on", []), list):
            err("E03", f"{tid} 的 depends_on 必须是数组")
        if t.get("parallel_group") is not None and not isinstance(t["parallel_group"], str):
            err("E05", f"{tid} 的 parallel_group 必须是字符串或不写")
        if t.get("interrupt") not in (None, "critical"):
            err("E34", f"{tid} 的 interrupt 只能是 critical 或不写")
        if t.get("effort") not in (None, "high", "max"):
            err("E35", f"{tid} 的 effort 只能是 high、max 或不写")
        elif t.get("effort") and t.get("tier") != "mid":
            warn("W06", f"{tid} 的 effort 只对中档（mid）任务有效，其它档位的思考强度是固定的，这一项会被忽略")
        if not as_list(t.get("touches")):
            warn("W01", f"{tid} 没有写涉及哪些文件或目录（touches）")
        clean.append(
            {
                "id": tid,
                "kind": "leaf",
                "parent": parent,
                "title": str(t.get("title", "")).strip(),
                "step": step,
                "tier": t.get("tier"),
                "effort": "max" if (t.get("tier") == "mid" and t.get("effort") == "max") else "high",
                "goal": str(t.get("goal", "") or "").strip(),
                "acceptance": as_list(t.get("acceptance")),
                "touches": sorted({norm_path(x) for x in as_list(t.get("touches"))}),
                "depends_on": as_list(t.get("depends_on")),
                "parallel_group": t.get("parallel_group") or None,
                "permissions": norm_perms(t.get("permissions"), tid, policy, err),
                "interrupt": t.get("interrupt"),
                "why_critical": str(t.get("why_critical") or "").strip(),
                "why_heavy": str(t.get("why_heavy") or "").strip(),
            }
        )
    by_id = {c["id"]: c for c in clean}
    kids = defaultdict(list)
    for c in clean:
        if c["parent"]:
            kids[c["parent"]].append(c["id"])
    for gid, g in raw_groups.items():
        n = len(kids[gid])
        if n < 2:
            err("E23", f"父任务 {gid} 至少要有 2 个子任务（现在 {n} 个）。只有一个就直接写成普通小步骤")
        if g.get("step") not in step_ids:
            err("E02", f"父任务 {gid} 的 step（所属大步骤）不存在：{g.get('step')}")
        nums = sorted(int(CHILD_ID_RE.match(k).group(2)) for k in kids[gid])
        if nums and nums != list(range(1, n + 1)):
            warn("W03", f"父任务 {gid} 的子任务编号不连续：{nums}（建议从 1 连续编到 n）")
        for k in kids[gid]:
            if by_id[k]["step"] != g.get("step"):
                err("E24", f"子任务 {k} 的 step 和父任务 {gid} 不一致")
    for c in clean:
        for d in c["depends_on"]:
            if d == c["id"]:
                err("E04", f"{c['id']} 依赖自己")
            elif d not in task_ids:
                err("E03", f"{c['id']} 依赖的对象不存在：{d}")
            elif d == c["parent"]:
                err("E25", f"{c['id']} 不能依赖它自己的父任务 {d}：父任务要等所有子任务完成，这样它永远开始不了")
        c["depends_on"] = sorted(set(c["depends_on"]), key=natkey)
    for gid, g in raw_groups.items():
        for d in as_list(g.get("depends_on")):
            if d in kids[gid]:
                err("E25", f"父任务 {gid} 不能依赖它自己的子任务 {d}")
    leaf_ids = set(by_id)
    for c in clean:
        refs = list(c["depends_on"])
        if c["parent"] in raw_groups:
            # 父任务的依赖等于它的每个子任务都要等的东西
            refs += as_list(raw_groups[c["parent"]].get("depends_on"))
        expanded = []
        for d in refs:
            if d in raw_groups:
                expanded.extend(k for k in kids[d] if k in leaf_ids)
            elif d in leaf_ids:
                expanded.append(d)
        c["deps_expanded"] = sorted(set(expanded) - {c["id"]}, key=natkey)
    layers, cyclic = compute_layers(clean)
    if layers is None:
        err("E04", f"存在循环依赖，牵涉：{'、'.join(cyclic)}")
        layers = {}
    for c in clean:
        c["layer"] = layers.get(c["id"], 0)
    pgroups = defaultdict(list)
    for c in clean:
        if c["parallel_group"]:
            pgroups[c["parallel_group"]].append(c)
    for gname in sorted(pgroups, key=natkey):
        members = sorted(pgroups[gname], key=lambda t: natkey(t["id"]))
        names = "、".join(t["id"] for t in members)
        if len(members) > cfg["max_parallel"]:
            err("E05", f"并行组 {gname} 有 {len(members)} 个小步骤，超过并行上限 {cfg['max_parallel']}（{names}）")
        for a in members:
            for b in members:
                if a is not b and a["id"] in b["deps_expanded"]:
                    err("E06", f"并行组 {gname} 里 {b['id']} 依赖 {a['id']}，有先后关系的不能同时做")
        waves = {layers.get(m["id"]) for m in members} if layers else set()
        if len(waves) > 1:
            err("E06", f"并行组 {gname} 的成员不在同一波次（{names}）。要么补上漏写的依赖，要么把它们拆出同一个组")
        if len({(m["parent"], m["step"]) for m in members}) > 1:
            err("E29", f"并行组 {gname} 的成员必须归同一个对话管（同一个父任务下，或同一个大步骤的直属小步骤）：{names}")
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                for pa in a["touches"]:
                    for pb in b["touches"]:
                        if paths_overlap(pa, pb):
                            err(
                                "E08",
                                f"并行组 {gname} 里 {a['id']} 和 {b['id']} 都要动 {pa if len(pa) <= len(pb) else pb}，"
                                "同时改会互相覆盖。把它们拆出同一个组，或者把 touches 写细到互不重叠",
                            )
    heavy = [c["id"] for c in clean if c["tier"] == "heavy"]
    ratio = (len(heavy) / len(clean)) if clean else 0.0
    if heavy and ratio > cfg["heavy_ratio_strict"]:
        missing = [h for h in heavy if not by_id[h]["why_heavy"]]
        warn("W02", f"重任务占比 {ratio:.0%}，超过 {cfg['heavy_ratio_strict']:.0%}，进入严格审核：{'、'.join(heavy)}")
        if missing:
            err("E28", f"重任务占比 {ratio:.0%}，超过 {cfg['heavy_ratio_strict']:.0%}：每个重任务都要写 why_heavy（为什么拆不开）。缺理由：{'、'.join(missing)}")
    dispatched = apply_dispatch(steps if isinstance(steps, list) else [], clean, cfg, warnings)
    return errors, warnings, {"layers": layers, "groups": pgroups, "clean": clean, "steps": dispatched, "heavy": heavy, "ratio": ratio}


# ---- (continued 2) ----
# ---------- 调度：下一批该派谁 ----------


def sortkey(t: dict) -> list:
    return natkey(t["id"])


def is_ready(t: dict, by_id: dict) -> bool:
    deps = t.get("deps_expanded")
    if deps is None:
        deps = t.get("depends_on", [])
    return t["status"] in FRESH and all(by_id[d]["status"] in SETTLED for d in deps if d in by_id)


def compute_next(data: dict, cfg: dict, sessions: list, scope=None) -> dict:
    """scope 为空是总调度的视角；传 {"step": 大步骤, "group": 父任务或 None} 是牵头对话的视角。"""
    tasks = leaves_of(data["tasks"])
    by_id = {t["id"]: t for t in tasks}
    dispatch = {s["id"]: s["dispatch"] for s in data["steps"]}

    def in_scope(t: dict) -> bool:
        if not scope:
            return unit_of(t, dispatch)[0] == "direct"
        if t["step"] != scope.get("step"):
            return False
        return (t.get("parent") or None) == scope.get("group")

    def item(t: dict, role: str) -> dict:
        return {
            "id": t["id"],
            "title": t["title"],
            "tier": t["tier"],
            "effort": t.get("effort", "high"),
            "tier_label": TIER_LABEL.get(t["tier"], ""),
            "step": t["step"],
            "parent": t.get("parent"),
            "role": role,
            "parallel_group": t.get("parallel_group"),
            "depends_on": t.get("deps_expanded") or t["depends_on"],
            "review_round": t["review_round"],
            "reject_count": t["reject_count"],
            "interrupt": t.get("interrupt"),
            "agent": t.get("agent"),
        }

    def role_for(t: dict) -> str:
        return worker_role(t)

    def result(kind: str, message: str, batch: list | None = None, **extra) -> dict:
        out = {"kind": kind, "message": message, "batch": batch or []}
        out.update(extra)
        return out

    def names_of(lst: list) -> str:
        return "、".join(f"{t['id']}（{STATUS_LABEL[t['status']]}）" for t in sorted(lst, key=sortkey))

    if not tasks:
        return result("empty", "还没有导入任务树。")
    phase = data["phase"]
    stop = data.get("stop") or {}
    if phase == "done":
        return result("done", "项目已收尾。")
    if phase == "paused":
        return result("paused", "项目已暂停，不派发。等用户说继续。")
    if phase == "replanning":
        return result("paused", "正在改计划，不派发。")

    active = [t for t in tasks if t["status"] in ACTIVE]
    waiting = sorted([t for t in tasks if t["status"] == "need_perm"], key=sortkey)

    # 停止中：不派任何新任务，只告诉调用方现在该怎么停
    if phase == "stopping":
        now_mode = stop.get("mode") == "now"
        finish = [t for t in active if now_mode and not stop.get("all") and t.get("interrupt") == "critical"]
        halt = [t for t in active if t not in finish]
        if not active and not waiting:
            return result("stop-finish", "都已停下。运行 `wf.py stop --finish` 转为暂停，并给用户出停止汇报。")
        parts = []
        if now_mode:
            if halt:
                parts.append("立即停掉（用 interrupt_agent 停它们的 worker，再逐个 interrupt）：" + names_of(halt))
            if finish:
                parts.append("标了「难收拾」，放行到完成（照常送审、通过、提交）：" + names_of(finish))
        else:
            if active:
                parts.append(
                    "收尾停止进行中。给这些在跑的 worker 发收尾消息（手上这一小步做到可交付就停，写好交付报告，"
                    "不要开始新的改动）：" + names_of(active)
                )
            parts.append("它们结束后照常送审、通过、提交；没做完的用 interrupt 记下做到哪。")
        if waiting:
            parts.append("等权限的，停止期间不批，原样记下：" + names_of(waiting))
        return result(
            "stop",
            " ".join(parts),
            [item(t, role_for(t)) for t in halt],
            to_stop=[t["id"] for t in halt],
            to_finish=[t["id"] for t in finish],
            waiting=[t["id"] for t in waiting],
            mode=stop.get("mode", "graceful"),
        )

    pool = [t for t in tasks if in_scope(t)]

    # 1 等权限：worker 申请了说明之外的权限，等派发方批
    wp = [t for t in waiting if t in pool]
    if wp:
        t = wp[0]
        return result(
            "need-perm",
            f"等权限：{t['id']} {t['title']}。运行 `wf.py permit {t['id']}` 看申请内容和谁能批。",
            [item(t, role_for(t))],
            waiting=[x["id"] for x in wp],
        )
    # 2 待复核：计划更新后，上游重做过，已完成的下游要快速复核一遍
    rc = sorted([t for t in pool if t["status"] == "recheck"], key=sortkey)
    if rc:
        t = rc[0]
        return result(
            "recheck",
            f"待复核：{t['id']} {t['title']}。派 debugger 快速复核，写 {t['id']}-review-r{t['review_round'] + 1}.md，再 pass 或 reject。",
            [item(t, "dev-team-debugger")],
        )
    # 3 打回修改：优先级最高，退给原 worker
    reworks = sorted([t for t in pool if t["status"] == "rework"], key=sortkey)
    if reworks:
        t = reworks[0]
        return result(
            "rework",
            f"打回修改：{t['id']} {t['title']}（已被打回 {t['reject_count']} 次）。先 start，再退给原 worker 修改，"
            f"让它看 {t['id']}-review-r{t['review_round']}.md。",
            [item(t, role_for(t))],
        )
    # 3 阻塞：等用户裁决。先拦住总调度去问用户，别让别的活把它盖住
    blocked = sorted([t for t in (tasks if not scope else pool) if t["status"] == "blocked"], key=sortkey)
    if blocked:
        detail = "；".join(f"{t['id']}：{t.get('block_reason', '')}" for t in blocked)
        who = "把原因转告用户" if not scope else "把原因转告总调度，由它请用户裁决"
        return result("blocked", f"有 {len(blocked)} 个小步骤阻塞。{who}：{detail}")
    # 4 并行组：整组一起派；组里已有开工的成员时，接着补发组内其余就绪的。
    # 前提：正在进行的小步骤都属于这个组（别的组的在干就要等它）。
    for gname, members in parallel_groups(tasks).items():
        ready = [m for m in members if is_ready(m, by_id)]
        if not ready:
            continue
        if any(t.get("parallel_group") != gname for t in active):
            continue
        batch = sorted([m for m in ready if m in pool], key=sortkey)
        if not batch:
            continue
        names = "、".join(f"{m['id']} {m['title']}" for m in batch)
        return result(
            "group",
            f"并行组 {gname} 待发 {len(batch)} 个：{names}。"
            + ("（组里已有开工的，接着补发同组就绪的）" if any(m["status"] in ACTIVE for m in members) else "整组同时进行。"),
            [item(m, role_for(m)) for m in batch],
            parallel_group=gname,
        )
    # 5 单个：没进并行组的小步骤，即使同时就绪也一个一个来。被中断的排在前面，先把做了一半的接上
    if not active:
        for t in sorted(pool, key=lambda t: (0 if t["status"] == "interrupted" else 1, natkey(t["id"]))):
            if is_ready(t, by_id) and not t.get("parallel_group"):
                note = ""
                if t["status"] == "interrupted":
                    note = "。这个任务上次被中断，可能留有部分改动：让 worker 先看已有改动再接着做，别重做"
                return result(
                    "task",
                    f"下一批：{t['id']} {t['title']}（{TIER_LABEL.get(t['tier'], '')}，{t['step']}）{note}",
                    [item(t, role_for(t))],
                )
    # 6 总调度的视角：哪个父任务或大步骤需要开牵头对话
    if not scope:
        units = [
            {"kind": "group", "id": g["id"], "title": g["title"], "step": g["step"]}
            for g in groups_of_tree(data["tasks"])
        ] + [{"kind": "step", "id": s["id"], "title": s["title"], "step": s["id"]} for s in data["steps"] if s["dispatch"] == "lead"]

        def in_unit(t: dict, u: dict) -> bool:
            return (t.get("parent") or None) == u["id"] if u["kind"] == "group" else (t["step"] == u["id"] and not t.get("parent"))

        for u in units:
            remaining = [t for t in tasks if in_unit(t, u) and t["status"] not in SETTLED]
            if not remaining:
                continue
            actionable = any(
                t["status"] in ("rework", "recheck", "blocked", "doing", "review", "need_perm", "interrupted")
                or (t["status"] == "todo" and all(by_id[d]["status"] in SETTLED for d in (t.get("deps_expanded") or []) if d in by_id))
                for t in remaining
            )
            if not actionable:
                continue
            has = any(
                x.get("role") == "lead"
                and x.get("step") == u["step"]
                and (x.get("group") or None) == (u["id"] if u["kind"] == "group" else None)
                and x.get("status", "active") == "active"
                for x in sessions
            )
            if not has:
                how = f"（父任务，子任务 {len(remaining)} 个没完成，由它逐个派 worker）" if u["kind"] == "group" else f"（还有 {len(remaining)} 个小步骤没完成）"
                return result(
                    "open-lead",
                    f"要开牵头对话：{u['id']} {u['title']}{how}。",
                    [],
                    unit=u,
                    remaining=[t["id"] for t in remaining],
                )
            busy = [t for t in remaining if t["status"] in ("rework", "recheck", "blocked", "doing", "review", "need_perm")]
            if busy:
                return result(
                    "lead-working",
                    f"牵头对话正在处理 {u['id']} {u['title']}：{names_of(busy)}。等它的通知；久等无消息就去问它或按恢复流程重开。",
                    [],
                    unit=u,
                )
    # 7 没有可派的
    if active:
        return result("wait", f"暂时没有可派的任务，有 {len(active)} 个在进行：{names_of(active)}。等它们的通知。")
    scope_tasks = pool if scope else tasks  # 牵头对话只看自己范围；总调度看全部（牵头的那几块上面已经处理过）
    if all(t["status"] in SETTLED for t in scope_tasks):
        return result("done", "这一块已全部完成。" if scope else "全部小步骤已完成。进入收尾。")
    return result("stuck", "没有可派的任务，但也没有全部完成。运行 doctor 看哪里不对。")


def next_hint(nxt: dict) -> str:
    kind = nxt["kind"]
    if kind == "open-lead":
        u = nxt["unit"]
        what = f"父任务 {u['id']}" if u["kind"] == "group" else f"大步骤 {u['id']}"
        return f"给{what}开一个牵头对话（做法见技能说明的「开牵头对话」一节；手动开时输入 /dev-team 牵头 {u['id']}）。"
    if kind == "lead-working":
        return "这一块由牵头对话负责。等它的通知；收到后先核对状态再记账。"
    if kind in ("task", "group"):
        return "按技能说明的「派发一个小步骤」逐个派发：写任务书（权限一节照抄 start 的输出）→ start → 派 worker → submit → 派 debugger → pass 或 reject。"
    if kind == "rework":
        return "start 这个小步骤，把审查报告退给原 worker 修改。"
    if kind == "recheck":
        return "派 debugger 对它做一次快速复核，然后 pass 或 reject。"
    if kind == "need-perm":
        return "用 permit 看申请内容：manager 可批的直接批，否则问用户；然后 start，让原 worker 接着做。"
    if kind == "stop":
        return "按消息里的名单执行停止动作，每停一个就 interrupt 记账。全部停下后运行 stop --finish。"
    if kind == "stop-finish":
        return "运行 `wf.py stop --finish`，然后把停止汇报讲给用户。"
    if kind == "wait":
        return "现在不派发。等 worker、debugger 或牵头对话的通知；收到后先核对文档和状态，再记账。"
    if kind == "blocked":
        return "把阻塞原因告诉用户，请用户裁决（decide）。"
    if kind == "done":
        return "进入收尾：跑最强的检查 → 整体审查 → 更新现状文档 → 请用户验收。"
    if kind == "paused":
        return "等用户说继续。"
    if kind == "empty":
        return "等规划对话导入任务树。"
    return "运行 doctor 排查。"


# ---------- 渲染：现状卡、看板、拓扑 ----------


def progress_of(tasks: list) -> dict:
    c = Counter(t["status"] for t in tasks)
    out = {"total": len(tasks)}
    for s in STATUS_ORDER:
        out[s] = c.get(s, 0)
    return out


def group_row(g: dict, leaves: list) -> dict:
    kids = [t for t in leaves if t.get("parent") == g["id"]]
    return {
        "id": g["id"],
        "title": g["title"],
        "goal": g.get("goal", ""),
        "step": g["step"],
        "status": g["status"],
        "status_label": STATUS_LABEL.get(g["status"], ""),
        "progress": progress_of(kids),
        "children": [k["id"] for k in kids],
    }


def step_rows(data: dict) -> list:
    leaves = leaves_of(data["tasks"])
    rows = []
    for s in data["steps"]:
        mine = [t for t in leaves if t["step"] == s["id"]]
        rows.append(
            {
                "id": s["id"],
                "title": s["title"],
                "goal": s.get("goal", ""),
                "dispatch": s["dispatch"],
                "dispatch_source": s.get("dispatch_source", ""),
                "dispatch_reason": s.get("dispatch_reason", ""),
                "progress": progress_of(mine),
                "direct": progress_of([t for t in mine if not t.get("parent")]),
                "groups": [group_row(g, leaves) for g in data["tasks"] if g.get("kind") == "group" and g["step"] == s["id"]],
            }
        )
    return rows


def lead_for(sessions: list, step: str, group: str | None) -> dict | None:
    for s in sessions:
        if s.get("role") == "lead" and s.get("step") == step and (s.get("group") or None) == group and s.get("status", "active") == "active":
            return s
    return None


def stop_lines(prj: Project, data: dict) -> list:
    stop = data.get("stop") or {}
    leaves = leaves_of(data["tasks"])
    how = {"graceful": "收尾停止", "now": "立即停止" + ("（全部）" if stop.get("all") else "")}.get(stop.get("mode"), "停止")
    L = [
        f"- 方式：{how}　发起：{stop.get('at', '')}　发起人：{stop.get('by', '')}",
        f"- 原因（用户原话）：{stop.get('reason', '')}",
    ]
    interrupted = sorted([t for t in leaves if t["status"] == "interrupted"], key=sortkey)
    waiting = sorted([t for t in leaves if t["status"] == "need_perm"], key=sortkey)
    active = [t for t in leaves if t["status"] in ACTIVE]
    critical = [t for t in active if stop.get("mode") == "now" and not stop.get("all") and t.get("interrupt") == "critical"]
    if interrupted:
        L.append("- 被中断（改动留在工作区、未提交）：" + "、".join(f"{t['id']} {t['title']}" for t in interrupted))
    if waiting:
        L.append("- 等权限：" + "、".join(f"{t['id']} {t['title']}" for t in waiting))
    if critical:
        L.append("- 放行到完成（难收拾）：" + "、".join(f"{t['id']} {t['title']}" for t in critical))
    if active and stop.get("mode") != "now":
        L.append("- 还在跑：" + "、".join(t["id"] for t in sorted(active, key=sortkey)))
    L.append("- 恢复：在总调度对话里说「继续」")
    return L


def render_state(prj: Project, data: dict, sessions: list, nxt: dict) -> str:
    leaves = leaves_of(data["tasks"])
    p = progress_of(leaves)
    L = [
        "# 现状卡",
        "",
        "> 由 `wf.py` 自动生成，不要手改。想知道项目现在到哪了，读这一个文件就够。",
        "",
        f"- 更新时间：{ts()}",
        f"- 项目：{data['project']}",
        f"- 阶段：{PHASE_LABEL.get(data['phase'], data['phase'])}",
        f"- 计划版本：v{data['plan_version']}",
        f"- 进度：已完成 {p['done']} / 共 {p['total']}（进行中 {p['doing']}，待审查 {p['review']}，"
        f"打回修改 {p['rework']}，待复核 {p['recheck']}，等权限 {p['need_perm']}，被中断 {p['interrupted']}，"
        f"阻塞 {p['blocked']}，跳过 {p['skipped']}）",
    ]
    if data.get("plan_change"):
        pc = data["plan_change"]
        L.append(f"- 改计划申请：{pc.get('reason', '')}（{pc.get('at', '')}，{pc.get('by', '')}）")
    if data.get("stop"):
        L += ["", "## 停止", ""] + stop_lines(prj, data)
    L += ["", "## 大步骤", "", "| 大步骤 | 标题 | 直管部分 | 进度 | 为什么这样派 |", "|---|---|---|---|---|"]
    for r in step_rows(data):
        how = "牵头对话" if r["dispatch"] == "lead" else "总调度直管"
        why = r["dispatch_reason"] or "—"
        L.append(f"| {r['id']} | {r['title']} | {how}（{r['direct']['done']}/{r['direct']['total']}） | {r['progress']['done']}/{r['progress']['total']} | {why} |")
    groups = [g for r in step_rows(data) for g in r["groups"]]
    if groups:
        L += ["", "## 父任务（各自由一个牵头对话负责）", "", "| 父任务 | 标题 | 所属大步骤 | 进度 | 牵头对话 |", "|---|---|---|---|---|"]
        for g in groups:
            lead = lead_for(sessions, g["step"], g["id"])
            who = "还没开" if g["status"] != "done" and not lead else (lead["id"] if lead else "—")
            L.append(f"| {g['id']} | {g['title']} | {g['step']} | {g['progress']['done']}/{g['progress']['total']} | {who} |")
    L += ["", "## 没做完的小步骤", ""]
    listed = False
    for status in ("doing", "review", "rework", "recheck", "need_perm", "blocked", "interrupted", "skipped"):
        for t in data["tasks"]:
            if t.get("kind") == "group" or t["status"] != status:
                continue
            listed = True
            extra = f"（已打回 {t['reject_count']} 次）" if t["reject_count"] else ""
            reason = f"　原因：{t['block_reason']}" if status == "blocked" else ""
            if status == "need_perm":
                items = (t.get("perm_request") or {}).get("items") or []
                reason = "　申请：" + "；".join(str(i.get("what", "")) for i in items)
            if status in ("skipped", "interrupted") and t.get("notes"):
                extra += f"　最后记录：{t['notes'][-1]['text']}"
            L.append(f"- {STATUS_LABEL[status]}：{t['id']} {t['title']}{extra}{reason}")
    if not listed:
        L.append("- 没有")
    L += ["", "## 下一批", "", f"- {nxt['message']}", f"- 接下来：{next_hint(nxt)}"]
    L += ["", "## 对话登记", ""]
    if sessions:
        L += ["| 角色 | 范围 | 对话编号 | 标题 | 状态 |", "|---|---|---|---|---|"]
        for s in sessions:
            scope = s.get("step") or "—"
            if s.get("group"):
                scope = f"{s['step']}/父任务 {s['group']}"
            L.append(f"| {s.get('role', '')} | {scope} | {s.get('id', '')} | {s.get('title', '')} | {s.get('status', '')} |")
    else:
        L.append("- 还没有登记任何对话")
    return "\n".join(L) + "\n"


def task_table(tasks: list) -> list:
    L = ["| 编号 | 标题 | 难度 | 状态 | 必须先完成 | 并行组 | 审查轮次 |", "|---|---|---|---|---|---|---|"]
    for t in tasks:
        badge = f"（已打回 {t['reject_count']} 次）" if t["reject_count"] else ""
        L.append(
            f"| {t['id']} | {t['title']} | {TIER_LABEL.get(t['tier'], '')} | {STATUS_LABEL[t['status']]}{badge} | "
            f"{'、'.join(t['depends_on']) or '无'} | {t.get('parallel_group') or '无'} | {t['review_round']} |"
        )
    return L


def render_kanban(data: dict) -> str:
    leaves = leaves_of(data["tasks"])
    p = progress_of(leaves)
    L = [
        "# 看板（自动生成，不要手改）",
        "",
        f"- 计划版本：v{data['plan_version']}　阶段：{PHASE_LABEL.get(data['phase'], data['phase'])}　生成时间：{ts()}",
        f"- 进度：已完成 {p['done']} / 共 {p['total']}",
        "",
        "同一份数据的网页版在 `board.html`（用浏览器打开，有看板、拓扑、任务树三个视图）。",
        "",
    ]
    for r in step_rows(data):
        how = "直属部分由牵头对话" if r["dispatch"] == "lead" else "直属部分由总调度直管"
        L += [f"## {r['id']} {r['title']}｜{how}｜{r['progress']['done']}/{r['progress']['total']}", ""]
        direct = [t for t in leaves if t["step"] == r["id"] and not t.get("parent")]
        if direct:
            L += task_table(sorted(direct, key=sortkey)) + [""]
        for g in r["groups"]:
            kids = sorted([t for t in leaves if t.get("parent") == g["id"]], key=sortkey)
            L += [f"### {g['id']} {g['title']}｜父任务｜牵头对话｜{g['progress']['done']}/{g['progress']['total']}", ""]
            L += task_table(kids) + [""]
    return "\n".join(L) + "\n"


def text_width(s: str) -> float:
    return sum(1.0 if ord(ch) > 0x2E7F else 0.55 for ch in s)


def wrap_text(s: str, limit: float, max_lines: int) -> list:
    lines, cur, width, truncated = [], "", 0.0, False
    for ch in s:
        w = 1.0 if ord(ch) > 0x2E7F else 0.55
        if width + w > limit:
            if len(lines) + 1 >= max_lines:
                truncated = True
                break
            lines.append(cur)
            cur, width = "", 0.0
        cur += ch
        width += w
    lines.append(cur)
    if truncated:
        lines[-1] = (lines[-1][:-1] if len(lines[-1]) > 1 else "") + "…"
    return lines


NODE_W, NODE_H, COL_W, ROW_H, MARGIN_X, MARGIN_Y = 204, 66, 268, 86, 30, 44
J_W, J_H = 56, 24
SVG_STYLE = (
    "<style>"
    "text{font-family:system-ui,'Microsoft YaHei','PingFang SC','Noto Sans CJK SC',sans-serif;}"
    ".edge{fill:none;stroke:#94a3b8;stroke-width:1.4}"
    ".edge.hl{stroke:#0f172a;stroke-width:2.6}"
    ".node rect{fill:#fff;stroke-width:1.6}"
    ".node{cursor:pointer}"
    ".node:hover rect,.node:focus rect{stroke-width:3.2}"
    ".nid{font-size:13px;font-weight:700;fill:#0f172a}"
    ".ntier{font-size:11px;font-weight:400;fill:#475569}"
    ".nstep{font-size:11px;fill:#64748b}"
    ".ntitle{font-size:12px;fill:#1e293b}"
    ".nrej{font-size:11px;font-weight:700;fill:#c2410c}"
    ".nint{font-size:11px;font-weight:700;fill:#b45309}"
    ".wave{font-size:12px;font-weight:700;fill:#475569}"
    ".pgroup{fill:rgba(14,165,233,0.06);stroke:#0ea5e9;stroke-dasharray:7 5;stroke-width:1.6}"
    ".pglabel{font-size:11px;font-weight:700;fill:#0369a1}"
    ".junc rect{fill:#eef2ff;stroke:#6366f1;stroke-dasharray:4 3;stroke-width:1.4}"
    ".junc text{font-size:12px;font-weight:700;fill:#3730a3}"
    ".st-todo rect{fill:#f8fafc}"
    ".st-doing rect{fill:#dbeafe}"
    ".st-review rect{fill:#ede9fe}"
    ".st-rework rect{fill:#ffedd5}"
    ".st-blocked rect{fill:#fee2e2}"
    ".st-recheck rect{fill:#fef9c3}"
    ".st-need_perm rect{fill:#fae8ff}"
    ".st-interrupted rect{fill:#e2e8f0;stroke-dasharray:5 3}"
    ".st-done rect{fill:#dcfce7}"
    ".st-skipped rect{fill:#e2e8f0}"
    ".st-skipped .ntitle{text-decoration:line-through}"
    "</style>"
)


def topology_svg(data: dict) -> str:
    """把任务树画成图：从左到右是波次，箭头是先后，虚线框是并行组，颜色是状态。
    父任务画成子任务后面的一个小汇总块：子任务的箭头先进它，再从它出去。"""
    tasks = leaves_of(data["tasks"])
    tree_groups = groups_of_tree(data["tasks"])
    if not tasks:
        w, h = 360, 60
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="任务拓扑图">{SVG_STYLE}<text x="16" y="36" class="wave">还没有导入任务树</text></svg>'
        )
    step_color = {s["id"]: STEP_COLORS[i % len(STEP_COLORS)] for i, s in enumerate(data["steps"])}
    by = {t["id"]: t for t in tasks}
    ncols = max(t.get("layer", 0) for t in tasks) + 1
    cols = [[] for _ in range(ncols)]
    for t in sorted(tasks, key=sortkey):
        cols[t.get("layer", 0)].append(t["id"])
    deps = {t["id"]: list(t.get("deps_expanded") or t["depends_on"]) for t in tasks}
    dependents = defaultdict(list)
    for i, ds in deps.items():
        for d in ds:
            dependents[d].append(i)
    group_of = {t["id"]: t.get("parallel_group") for t in tasks}
    row = {}
    for c in cols:
        for k, i in enumerate(c):
            row[i] = k

    def bary(ids, nbrs):
        # 重心法排序：让连线少交叉。同组成员用同一个重心，保证挨在一起
        raws = {}
        for i in ids:
            ns = [row[n] for n in nbrs(i) if n in row]
            raws[i] = sum(ns) / len(ns) if ns else None

        def key(i):
            r = raws[i]
            g = group_of[i]
            if g:
                vals = [raws[m] for m in ids if group_of[m] == g and raws[m] is not None]
                if vals:
                    return (sum(vals) / len(vals), natkey(i))
            if r is None:
                r = float(row[i])
            return (r, natkey(i))

        ids.sort(key=key)
        for k, i in enumerate(ids):
            row[i] = k

    for _ in range(3):
        for c in cols:
            bary(c, lambda i: deps[i])
        for c in reversed(cols):
            bary(c, lambda i: dependents[i])

    nrows = max(len(c) for c in cols)
    x_of = {i: MARGIN_X + by[i].get("layer", 0) * COL_W for i in by}
    y_of = {i: MARGIN_Y + row[i] * ROW_H for i in by}
    junctions = []
    for g in tree_groups:
        ch = [by[c] for c in g.get("children", []) if c in by]
        if not ch:
            continue
        last = max(c.get("layer", 0) for c in ch)
        jx = MARGIN_X + last * COL_W + NODE_W + 4
        jy = MARGIN_Y + sum(row[c["id"]] for c in ch) / len(ch) * ROW_H + (NODE_H - J_H) / 2
        junctions.append({"id": g["id"], "title": g["title"], "x": jx, "y": jy})
    junctions.sort(key=lambda j: (j["x"], j["y"]))
    for i in range(1, len(junctions)):
        a, b = junctions[i - 1], junctions[i]
        if abs(a["x"] - b["x"]) < 1 and b["y"] < a["y"] + J_H + 6:
            b["y"] = a["y"] + J_H + 6
    jof = {j["id"]: j for j in junctions}
    width = MARGIN_X * 2 + (ncols - 1) * COL_W + NODE_W
    height = max(MARGIN_Y + (nrows - 1) * ROW_H + NODE_H + 24, max([j["y"] + J_H + 16 for j in junctions] or [0]))
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="任务拓扑图">{SVG_STYLE}'
        '<defs><marker id="wf-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#94a3b8"/></marker></defs>'
    ]
    for c in range(ncols):
        out.append(
            f'<text x="{MARGIN_X + c * COL_W + NODE_W / 2}" y="22" text-anchor="middle" class="wave">第 {c + 1} 波</text>'
        )
    bend = 58

    def edge(x1, y1, x2, y2, src, dst):
        out.append(
            f'<path class="edge" data-from="{html.escape(src)}" data-to="{html.escape(dst)}" '
            f'd="M {x1} {y1} C {x1 + bend} {y1}, {x2 - bend} {y2}, {x2} {y2}" marker-end="url(#wf-arrow)"/>'
        )

    for t in tasks:
        x2, y2 = x_of[t["id"]], y_of[t["id"]] + NODE_H / 2
        for ref in t["depends_on"]:
            if ref in jof:
                j = jof[ref]
                edge(j["x"] + J_W, j["y"] + J_H / 2, x2, y2, ref, t["id"])
            elif ref in by:
                edge(x_of[ref] + NODE_W, y_of[ref] + NODE_H / 2, x2, y2, ref, t["id"])
    for t in tasks:
        if t.get("parent") in jof:
            j = jof[t["parent"]]
            edge(x_of[t["id"]] + NODE_W, y_of[t["id"]] + NODE_H / 2, j["x"], j["y"] + J_H / 2, t["id"], t["parent"])
    for gname, members in parallel_groups(tasks).items():
        xs = [x_of[m["id"]] for m in members]
        ys = [y_of[m["id"]] for m in members]
        gx, gy = min(xs) - 12, min(ys) - 20
        gw, gh = max(xs) - min(xs) + NODE_W + 24, max(ys) - min(ys) + NODE_H + 32
        out.append(f'<rect class="pgroup" x="{gx}" y="{gy}" width="{gw}" height="{gh}" rx="12"/>')
        out.append(f'<text class="pglabel" x="{gx + 10}" y="{gy + 14}">并行组 {html.escape(gname)}｜同时进行</text>')
    for j in junctions:
        out.append(
            f'<g class="junc" data-id="{html.escape(j["id"])}"><title>父任务 {html.escape(j["id"])} {html.escape(j["title"])}'
            '（子任务全部完成才算完成；由牵头对话负责）</title>'
            f'<rect x="{j["x"]}" y="{j["y"]}" width="{J_W}" height="{J_H}" rx="7"/>'
            f'<text x="{j["x"] + J_W / 2}" y="{j["y"] + 16}" text-anchor="middle">{html.escape(j["id"])}</text></g>'
        )
    for t in sorted(tasks, key=sortkey):
        i = t["id"]
        tier = TIER_LABEL.get(t["tier"], "")
        out.append(
            f'<g class="node st-{t["status"]}" data-id="{html.escape(i)}" transform="translate({x_of[i]},{y_of[i]})" tabindex="0">'
            f'<rect width="{NODE_W}" height="{NODE_H}" rx="9" stroke="{step_color.get(t["step"], "#334155")}"/>'
            f'<text x="10" y="18" class="nid">{html.escape(i)}'
            f'<tspan class="ntier" dx="6">{html.escape(tier)}</tspan></text>'
            f'<text x="{NODE_W - 10}" y="18" text-anchor="end" class="nstep">{html.escape(str(t["step"]))}</text>'
        )
        for k, line in enumerate(wrap_text(t["title"], 16.2, 2)):
            out.append(f'<text x="10" y="{35 + k * 16}" class="ntitle">{html.escape(line)}</text>')
        flag = ""
        if t["status"] == "interrupted":
            flag = "被中断"
        elif t["reject_count"]:
            flag = f"打回 {t['reject_count']} 次"
        if flag:
            out.append(f'<text x="{NODE_W - 10}" y="{NODE_H - 7}" text-anchor="end" class="nrej">{flag}</text>')
        if t.get("block_reason"):
            out.append(f'<title>{html.escape(t["block_reason"])}</title>')
        out.append("</g>")
    out.append("</svg>")
    return "".join(out)


def board_data(prj: Project, data: dict, sessions: list, nxt: dict) -> dict:
    tasks = []
    for t in leaves_of(data["tasks"]):
        tasks.append(
            {
                "id": t["id"],
                "title": t["title"],
                "step": t["step"],
                "parent": t.get("parent"),
                "tier": t["tier"],
                "effort": t.get("effort", "high"),
                "tier_label": TIER_LABEL.get(t["tier"], ""),
                "worker": worker_role(t),
                "goal": t["goal"],
                "acceptance": t["acceptance"],
                "touches": t.get("touches", []),
                "depends_on": t["depends_on"],
                "parallel_group": t.get("parallel_group"),
                "layer": t.get("layer", 0),
                "status": t["status"],
                "status_label": STATUS_LABEL[t["status"]],
                "review_round": t["review_round"],
                "reject_count": t["reject_count"],
                "started_at": t.get("started_at"),
                "finished_at": t.get("finished_at"),
                "block_reason": t.get("block_reason"),
                "interrupt": t.get("interrupt"),
                "why_critical": t.get("why_critical"),
                "why_heavy": t.get("why_heavy"),
                "permissions": perm_lines(eff_perms(t, prj.policy)),
                "perm_request": (t.get("perm_request") or {}).get("items"),
                "grants": t.get("grants") or [],
                "files": {
                    "brief": f"tasks/{t['id']}-brief.md",
                    "report": f"tasks/{t['id']}-report.md",
                    "review": f"tasks/{t['id']}-review-r{t['review_round']}.md" if t["review_round"] else None,
                },
            }
        )
    return {
        "generated_at": ts(),
        "project": data["project"],
        "plan_version": data["plan_version"],
        "phase": data["phase"],
        "phase_label": PHASE_LABEL.get(data["phase"], data["phase"]),
        "max_parallel": prj.cfg["max_parallel"],
        "progress": progress_of(leaves_of(data["tasks"])),
        "steps": step_rows(data),
        "groups": [g for r in step_rows(data) for g in r["groups"]],
        "tasks": tasks,
        "sessions": sessions,
        "next": {"kind": nxt["kind"], "message": nxt["message"]},
        "plan_change": data.get("plan_change"),
        "stop": data.get("stop"),
        "status_label": STATUS_LABEL,
        "status_order": STATUS_ORDER,
        "topology_svg": topology_svg(data),
    }


def render_all(prj: Project, data: dict) -> dict:
    """重画所有"现状类"文件：现状卡、文字看板、网页看板、拓扑图。返回下一批。"""
    sessions = prj.load_sessions()
    nxt = compute_next(data, prj.cfg, sessions)
    atomic_write(prj.wf / "STATE.md", render_state(prj, data, sessions, nxt))
    atomic_write(prj.wf / "KANBAN.md", render_kanban(data))
    atomic_write(prj.wf / "topology.svg", topology_svg(data))
    template = SKILL_DIR / "assets" / "board.html"
    if template.exists():
        try:
            atomic_write(prj.wf / "board.html", read_text(template))
        except OSError:
            pass
    elif not (prj.wf / "board.html").exists():
        atomic_write(
            prj.wf / "board.html",
            "<!doctype html><meta charset=utf-8><title>dev-team 看板</title>"
            "<p>看板模板缺失，数据在 board-data.js。</p><script src=\"board-data.js\"></script>",
        )
    atomic_write(prj.wf / "board-data.js", "window.WF_DATA = " + json.dumps(board_data(prj, data, sessions, nxt), ensure_ascii=False) + ";\n")
    return nxt


def task_doc_paths(tid: str) -> list:
    return [f"{WF_DIR}/tasks/{tid}-brief.md", f"{WF_DIR}/tasks/{tid}-report.md"]


# ---------- 读交付报告、审查报告 ----------


def read_block(path: Path, kind: str) -> dict:
    if not path.exists():
        raise UserError(f"找不到文件：{path}")
    m = BLOCK_RES[kind].search(read_text(path))
    if not m:
        raise UserError(f"{path.name} 的最上面缺少 `{kind}` JSON 块。按角色说明里的格式补上再试。")
    try:
        obj = json.loads(m.group(1))
    except ValueError as exc:
        raise UserError(f"{path.name} 的 `{kind}` 块不是合法 JSON：{exc}")
    if not isinstance(obj, dict):
        raise UserError(f"{path.name} 的 `{kind}` 块必须是一个对象")
    return obj


def norm_perm_items(raw, field: str, path: Path, required: bool) -> list:
    """把报告里的 needs_permission / permissions_used 规范成 [{category, value, what, why}]。"""
    items = []
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise UserError(f"{path.name} 的 {field} 必须是数组。")
    for it in raw:
        if isinstance(it, str):
            items.append({"category": None, "value": None, "what": it.strip(), "why": ""})
        elif isinstance(it, dict):
            what = str(it.get("what") or it.get("value") or "").strip()
            items.append(
                {
                    "category": it.get("category") or None,
                    "value": str(it.get("value")).strip() if it.get("value") not in (None, "") else None,
                    "what": what,
                    "why": str(it.get("why") or "").strip(),
                }
            )
        else:
            raise UserError(f"{path.name} 的 {field} 里有一项不是字符串也不是对象。")
    if required and not any(x["what"] for x in items):
        raise UserError(f"{path.name} 的 {field} 里至少要有一条，每条写清要什么（what）。")
    return [x for x in items if x["what"]]


def validate_report(obj: dict, tid: str, path: Path) -> dict:
    """校验交付报告的 JSON 块，返回规范化后的需要权限/已用权限条目。"""
    if obj.get("task") != tid:
        raise UserError(f"{path.name} 的 task 字段是 {obj.get('task')!r}，应该是 {tid!r}。")
    if obj.get("status") not in ("done", "partial", "blocked", "need_permission"):
        raise UserError(f"{path.name} 的 status 只能是 done、partial、blocked、need_permission。")
    if not isinstance(obj.get("changed_files", []), list):
        raise UserError(f"{path.name} 的 changed_files 必须是数组。")
    needs = norm_perm_items(obj.get("needs_permission"), "needs_permission", path, obj.get("status") == "need_permission")
    used = norm_perm_items(obj.get("permissions_used"), "permissions_used", path, False)
    return {"needs": needs, "used": used}


def validate_review(obj: dict, tid: str, rnd: int, path: Path) -> None:
    if obj.get("task") != tid:
        raise UserError(f"{path.name} 的 task 字段是 {obj.get('task')!r}，应该是 {tid!r}。")
    if obj.get("verdict") not in ("pass", "reject"):
        raise UserError(f"{path.name} 的 verdict 只能是 pass 或 reject。")
    if obj.get("verdict") == "reject" and not obj.get("findings"):
        raise UserError(f"{path.name} 的 verdict 是 reject，findings 里至少要有一条问题。")
    if obj.get("round") != rnd:
        raise UserError(f"{path.name} 的 round 是 {obj.get('round')!r}，这一轮应该是 {rnd}。")


# ---- (continued 3) ----
# ---------- 命令：初始化与记录类文档 ----------


def open_project(args) -> Project:
    return Project(find_root(args.root))


def get_task(data: dict, tid: str) -> dict:
    for t in data["tasks"]:
        if t["id"] == tid:
            if t.get("kind") == "group":
                raise UserError(f"{tid} 是父任务，不能直接派发或记账。操作它的子任务：{'、'.join(t.get('children', []))}。")
            return t
    raise UserError(f"没有编号为 {tid} 的小步骤。")


def add_note(t: dict, actor: str, text: str) -> None:
    t.setdefault("notes", []).append({"at": ts(), "actor": actor, "text": text})


def append_record(path: Path, text: str) -> None:
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(text)


def cmd_init(args) -> dict:
    if args.root:
        root = Path(args.root).resolve()
    else:
        # DSH 适配：项目根就是会话工作区（当前目录），不再读 ZCODE_PROJECT_DIR。
        root = Path.cwd().resolve()
    wf = root / WF_DIR
    if wf.exists():
        raise UserError(f"{wf} 已经存在，这个项目初始化过了。要接着做就说“继续”。")
    wf.mkdir(parents=True)
    (wf / "plans").mkdir()
    (wf / "tasks").mkdir()
    template = SKILL_DIR / "references" / "WORKFLOW-README.md"
    atomic_write(wf / "README.md", read_text(template) if template.exists() else "# .workflow 约定\n")
    atomic_write(wf / ".gitignore", ".lock\n*.tmp-*\n.*.tmp-*\n.commitmsg-*\n")
    atomic_write(wf / "config.json", dump_json(DEFAULT_CONFIG))
    perm_template = SKILL_DIR / "references" / "permissions.json"
    atomic_write(wf / "permissions.json", read_text(perm_template) if perm_template.exists() else dump_json(DEFAULT_PERMISSIONS))
    data = {
        "schema": 2,
        "project": args.name or root.name,
        "plan_version": 0,
        "phase": "planning",
        "plan_change": None,
        "stop": None,
        "resume_phase": None,
        "steps": [],
        "tasks": [],
    }
    atomic_write(wf / "tasks.json", dump_json(data))
    atomic_write(wf / "sessions.json", dump_json({"sessions": []}))
    atomic_write(wf / "journal.jsonl", "")
    atomic_write(
        wf / "ARCHITECTURE.md",
        "# 程序结构速览\n\n"
        "> 现状类文档：始终等于程序当前的结构。写给大家看，用大白话，不堆代码术语。\n\n"
        "## 当前结构\n\n（初始化时还没有内容。规划对话摸清代码后填写；worker 改了结构时，"
        "由派发它的对话在审查通过前更新。）\n\n"
        "## 目标结构\n\n（规划对话在计划定稿后填写：这次做完以后程序会变成什么样。）\n\n"
        "## 变更记录\n\n| 时间 | 小步骤 | 变了什么 |\n|---|---|---|\n",
    )
    req = (
        "# 需求原话\n\n"
        "> 只增不改。用户说的原话按时间顺序记在这里，不要改写、不要删、不要总结。\n"
        "> 追加用 `wf.py request-add --text \"…\"`。\n\n"
    )
    if args.request:
        req += f"## {ts()}\n\n{args.request.strip()}\n\n"
    atomic_write(wf / "requirements.md", req)
    atomic_write(
        wf / "decisions.md",
        "# 决策记录\n\n"
        "> 只增不改。记下问过用户什么、用户怎么答的、因此定成了什么、为什么。\n"
        "> 追加用 `wf.py decision-add --question \"…\" --answer \"…\" --decision \"…\"`。\n\n",
    )
    prj = Project(root)
    render_all(prj, data)
    prj.log("wf", "init", project=data["project"])
    result = {"root": str(root), "project": data["project"], "workflow_dir": str(wf), "git": "none"}
    say(f"已初始化 {wf}")
    r = git(prj, "rev-parse", "--is-inside-work-tree")
    if r is not None and r.returncode == 0 and r.stdout.strip() == "true":
        result["git"] = "repo"
        say("git：这个项目在 git 仓库里，小步骤通过后会自动提交存档点。")
        dirty = git_dirty(prj)
        if dirty:
            result["git"] = "repo-dirty"
            say(f"提醒：工作区里已经有 {len(dirty)} 处未提交的改动。它们会被卷进第一个存档点，建议先提交或暂存。")
    else:
        say("提醒：这个项目不是 git 仓库，不会有存档点，断点续做只能靠文档。建议先 git init。")
    say(f"权限配置在 {wf / 'permissions.json'}：所有 worker 的基础许可、manager 能直接批的类别。想改随时改。")
    return result


def cmd_request_add(args) -> dict:
    prj = open_project(args)
    append_record(prj.wf / "requirements.md", f"## {ts()}\n\n{args.text.strip()}\n\n")
    prj.log(actor_of(prj, args.actor)["label"], "request_add")
    say("已记入 requirements.md")
    return {"ok": True}


def cmd_decision_add(args) -> dict:
    prj = open_project(args)
    path = prj.wf / "decisions.md"
    existing = read_text(path) if path.exists() else ""
    number = len(re.findall(r"^## D\d+", existing, re.M)) + 1
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    text = f"## D{number}　{stamp}\n\n- 问：{args.question.strip()}\n- 用户答（原话）：{args.answer.strip()}\n"
    if args.decision:
        text += f"- 因此定为：{args.decision.strip()}\n"
    if args.why:
        text += f"- 为什么：{args.why.strip()}\n"
    append_record(path, text + "\n")
    prj.log(actor_of(prj, args.actor)["label"], "decision_add", decision=f"D{number}")
    say(f"已记入 decisions.md（D{number}）")
    return {"ok": True, "id": f"D{number}"}


# ---------- 命令：导入任务树 ----------


def load_plan(prj: Project, file: str, version: int | None):
    path = Path(file)
    if not path.is_absolute():
        path = (Path.cwd() / file).resolve()
        if not path.exists():
            path = (prj.root / file).resolve()
    plan = read_json(path)
    m = re.search(r"plan-v(\d+)", path.name)
    ver = version or (int(m.group(1)) if m else 0)
    if ver < 1:
        raise UserError("读不出计划版本号。文件名应该形如 plan-v1-tasks.json，或者用 --version 指定。")
    return plan, path, ver


def build_tree(plan: dict, extra: dict, old_tasks: list):
    """把校验过的计划变成任务树记录。内容没变的小步骤保留原来的进度。"""
    old = {t["id"]: t for t in old_tasks}
    clean = extra["clean"]
    kids = defaultdict(list)
    for c in clean:
        if c["parent"]:
            kids[c["parent"]].append(c["id"])
    raw_groups = {
        t["id"]: t
        for t in plan.get("tasks", [])
        if isinstance(t, dict) and isinstance(t.get("id"), str) and (t.get("group") is True or t.get("kind") == "group")
    }
    new_tasks, changed, added = [], [], []
    for gid in sorted(raw_groups, key=natkey):
        g = raw_groups[gid]
        t = {
            "id": gid,
            "kind": "group",
            "title": str(g.get("title", "")).strip(),
            "step": g.get("step"),
            "goal": str(g.get("goal", "") or "").strip(),
            "depends_on": as_list(g.get("depends_on")),
            "children": sorted(kids.get(gid, []), key=natkey),
            "status": "todo",
            "review_round": 0,
            "reject_count": 0,
            "notes": [],
        }
        o = old.get(gid)
        if o and o.get("kind") == "group":
            t["notes"] = list(o.get("notes", []))
        elif o:
            add_note(t, "wf", "由原来的小步骤改成了父任务")
        elif old:
            added.append(gid)
        new_tasks.append(t)
    carry_keys = (
        "status", "review_round", "reject_count", "restarts", "started_at", "finished_at", "actor", "agent",
        "block_reason", "prev_status", "interrupted_at", "perm_request", "grants",
    )
    for c in sorted(clean, key=sortkey):
        digest = spec_hash(c)
        t = {"id": c["id"], **{k: c[k] for k in SPEC_KEYS}}
        t.update(
            kind="leaf",
            parent=c["parent"],
            deps_expanded=c["deps_expanded"],
            layer=c["layer"],
            permissions=c["permissions"],
            effort=c["effort"],
            interrupt=c["interrupt"],
            why_critical=c["why_critical"],
            why_heavy=c["why_heavy"],
            spec_hash=digest,
            status="todo",
            review_round=0,
            reject_count=0,
            restarts=0,
            started_at=None,
            finished_at=None,
            actor=None,
            agent=None,
            block_reason=None,
            prev_status=None,
            interrupted_at=None,
            perm_request=None,
            grants=[],
            notes=[],
        )
        o = old.get(c["id"])
        if o and o.get("kind", "leaf") == "leaf" and o.get("spec_hash") == digest:
            for key in carry_keys:
                if key in o:
                    t[key] = o[key]
            t["notes"] = list(o.get("notes", []))
        elif o and o.get("kind", "leaf") == "leaf":
            was = STATUS_LABEL.get(o.get("status"), str(o.get("status")))
            if o.get("status") in SETTLED:
                changed.append(c["id"])
                add_note(t, "wf", f"计划更新：小步骤内容变了（原来是{was}），重新排队")
            else:
                add_note(t, "wf", f"计划更新：小步骤内容变了，之前的进度作废（原来是{was}）")
        elif old:
            added.append(c["id"])
        new_tasks.append(t)
    by_new = {t["id"]: t for t in new_tasks}
    leaves_new = [t for t in new_tasks if t["kind"] == "leaf"]
    dropped = [o["id"] for o in old_tasks if o["id"] not in by_new]
    rechecked = []
    seeds = set(changed) | {x for x in added if by_new[x]["kind"] == "leaf"}
    if seeds:
        dependents = defaultdict(list)
        for t in leaves_new:
            for d in t["deps_expanded"]:
                dependents[d].append(t["id"])
        seen, queue = set(seeds), sorted(seeds, key=natkey)
        while queue:
            cur = queue.pop(0)
            for child in dependents[cur]:
                if child in seen:
                    continue
                seen.add(child)
                ct = by_new[child]
                if ct["status"] == "done":
                    ct["status"] = "recheck"
                    rechecked.append(child)
                    add_note(ct, "wf", "计划更新：它依赖的小步骤要重做，先复核再继续")
                queue.append(child)
    sync_groups({"tasks": new_tasks, "steps": extra["steps"]})
    summary = {"changed": changed, "added": added, "dropped": dropped, "rechecked": rechecked}
    return extra["steps"], new_tasks, summary


def cmd_import(args) -> dict:
    prj = open_project(args)
    plan, path, version = load_plan(prj, args.file, args.version)
    errors, warnings, extra = validate_plan(plan, prj.cfg, prj.policy)
    if errors:
        say(f"校验没通过，共 {len(errors)} 个问题：")
        for e in errors:
            say(f"  [{e['code']}] {e['message']}")
        if warnings:
            say("提醒：")
            for w in warnings:
                say(f"  [{w['code']}] {w['message']}")
        raise UserError("拓扑校验没通过，什么都没有写入。", {"errors": errors, "warnings": warnings})
    dispatch = extra["steps"]
    tree_groups = [t for t in plan.get("tasks", []) if isinstance(t, dict) and (t.get("group") is True or t.get("kind") == "group")]
    kid_count = Counter(c["parent"] for c in extra["clean"] if c["parent"])
    result = {
        "file": str(path),
        "plan_version": version,
        "warnings": warnings,
        "dispatch": dispatch,
        "groups": [{"id": g["id"], "title": str(g.get("title", "")), "children": kid_count.get(g["id"], 0)} for g in tree_groups],
        "heavy": extra["heavy"],
        "heavy_ratio": extra["ratio"],
        "applied": False,
    }
    say(f"校验通过：{len(extra['clean'])} 个小步骤，{len(dispatch)} 个大步骤（计划 v{version}）。")
    say("派发方式：")
    for d in dispatch:
        how = "直属部分交给牵头对话" if d["dispatch"] == "lead" else "直属部分由总调度直管"
        say(f"  {d['id']} {d['title']}：{how}。{d['dispatch_reason']}")
    for g in result["groups"]:
        say(f"  父任务 {g['id']} {g['title']}：开一个牵头对话，由它给 {g['children']} 个子任务派 worker。")
    if result["heavy"]:
        strict = result["heavy_ratio"] > prj.cfg["heavy_ratio_strict"]
        say(f"重任务 {len(result['heavy'])} 个，占比 {result['heavy_ratio']:.0%}" + ("（严格审核）：" if strict else "：") + "、".join(result["heavy"]))
    if warnings:
        say("提醒：")
        for w in warnings:
            say(f"  [{w['code']}] {w['message']}")
    if not args.apply:
        say("（只是校验，没有写入任务树。确认要用了，加 --apply。）")
        return result
    try:
        path.relative_to(prj.plans)
    except ValueError:
        raise UserError(f"要应用的任务树文件必须放在 {prj.plans} 下面（计划要归档），把文件挪过去再导入。")
    with Lock(prj.wf):
        actor = actor_of(prj, args.actor)
        require_role(actor, "manager", "planner")
        data = prj.load()
        old_version = data["plan_version"]
        steps, tasks, summary = build_tree(plan, extra, data["tasks"])
        data["steps"], data["tasks"], data["plan_version"] = steps, tasks, version
        if data["phase"] == "done":
            data["phase"] = "executing"
        prj.save(data)
        prj.log(
            actor["label"],
            "import",
            task="-",
            plan_version=version,
            **{"from": old_version, "tasks": len(leaves_of(tasks)), **{k: v for k, v in summary.items() if v}},
        )
        nxt = render_all(prj, data)
    result.update(applied=True, **summary, next=nxt)
    say(f"已写入任务树：计划 v{old_version} → v{version}。")
    for key, label in (("changed", "内容变了、重新排队"), ("rechecked", "上游要重做、改为待复核"), ("added", "新增"), ("dropped", "已从计划移除")):
        if summary[key]:
            say(f"  {label}：{'、'.join(summary[key])}")
    say(f"下一批：{nxt['message']}")
    return result


# ---------- 命令：状态流转 ----------


def guard_dispatcher(prj: Project, data: dict, t: dict, actor: dict, force: bool, manager_always: bool = False) -> None:
    """派发权检查：直属小步骤只有 manager 能操作；父任务的子任务只有该父任务的牵头对话能操作；
    整体交给牵头对话的大步骤，只有那个牵头对话能操作。没登记的对话一律拒绝。"""
    if actor["role"] not in ("manager", "lead"):
        raise UserError(
            f"这个对话还没有登记，或角色不对（当前：{actor['role']}）。"
            "先运行 session-register 登记角色；如果你是 worker 或 debugger，记账由派发方来做，不用你操作。"
        )
    if actor["role"] == "manager" and (manager_always or force):
        return
    kind, key = unit_of(t, {s["id"]: s["dispatch"] for s in data["steps"]})
    if kind == "group":
        mine = actor["role"] == "lead" and actor["step"] == t["step"] and actor["group"] == key
        if not mine and not force:
            raise UserError(
                f"{t['id']} 是父任务 {key} 的子任务，只能由 {key} 的牵头对话操作（manager 也不能直接派）。"
                "manager 确实需要代劳时加 --force，并在 --note 里写原因。"
            )
    elif kind == "step":
        mine = actor["role"] == "lead" and actor["step"] == key and not actor["group"]
        if not mine and not force:
            raise UserError(f"{t['id']} 属于交给牵头对话的大步骤 {key}，只能由 {key} 的牵头对话操作。manager 确实需要代劳时加 --force。")
    elif actor["role"] == "lead" and not force:
        raise UserError(f"{t['id']} 属于总调度直管的小步骤，牵头对话不能操作它。")


def active_others(data: dict, tid: str) -> list:
    return [x for x in leaves_of(data["tasks"]) if x["status"] in ACTIVE and x["id"] != tid]


def cmd_start(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        if data["phase"] != "executing":
            raise UserError(f"项目现在是「{PHASE_LABEL[data['phase']]}」，只有「执行中」阶段才能派发。")
        guard_dispatcher(prj, data, t, actor, args.force)
        if t["status"] not in STARTABLE:
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，不能 start。")
        if not prj.brief(t["id"]).exists():
            raise UserError(f"还没有任务书 {WF_DIR}/tasks/{t['id']}-brief.md。先写任务书，再 start。")
        by_id = {x["id"]: x for x in leaves_of(data["tasks"])}
        unsat = [d for d in t["deps_expanded"] if by_id[d]["status"] not in SETTLED]
        if unsat:
            raise UserError(f"{t['id']} 的前置还没完成：{'、'.join(unsat)}。")
        others = active_others(data, t["id"])
        group = t.get("parallel_group")
        if group:
            outsiders = [x for x in others if x.get("parallel_group") != group]
            if outsiders:
                names = "、".join(f"{x['id']}（{STATUS_LABEL[x['status']]}）" for x in outsiders)
                raise UserError(f"有不属于并行组 {group} 的任务在进行：{names}。并行组只能和同组的任务同时进行，等它们结束。")
        elif others:
            names = "、".join(f"{x['id']}（{STATUS_LABEL[x['status']]}）" for x in others)
            raise UserError(f"还有任务在进行：{names}。没声明并行组的小步骤必须一个一个来。")
        doing = [x for x in leaves_of(data["tasks"]) if x["status"] == "doing" and x["id"] != t["id"]]
        if len(doing) + 1 > prj.cfg["max_parallel"]:
            raise UserError(f"同时干活的小步骤不能超过 {prj.cfg['max_parallel']} 个（正在进行：{'、'.join(x['id'] for x in doing)}）。")
        was = t["status"]
        if was in ("doing", "interrupted", "need_perm"):
            t["restarts"] = t.get("restarts", 0) + 1
        if was == "need_perm":
            add_note(t, actor["label"], "权限申请已处理，继续派发")
            t["perm_request"] = None
        t.update(status="doing", started_at=ts(), actor=actor["label"], block_reason=None)
        if args.agent:
            t["agent"] = args.agent.strip()
        if args.note:
            add_note(t, actor["label"], args.note)
        sync_groups(data)
        prj.save(data)
        prj.log(actor["label"], "restart" if was == "doing" else "start", task=t["id"], **{"from": was, "to": "doing"}, note=args.note)
        nxt = render_all(prj, data)
    eff = eff_perms(t, prj.policy)
    perms = perm_lines(eff)
    say(f"{t['id']} {t['title']}：{STATUS_LABEL[was]} → 进行中。用 {worker_role(t)} 去做。")
    say("任务书的「权限」一节照抄下面这段：")
    for line in perms:
        say("  " + line)
    say("  " + perm_footer())
    if was == "interrupted":
        hint = f"原 worker {t.get('agent')} 还在的话，用 send_message 让它接着做；" if t.get("agent") else ""
        say(f"提醒：这个任务上次被中断，可能留有部分改动。{hint}让 worker 先看 git 改动和已有报告，接着做，别重做。")
    return {"ok": True, "id": t["id"], "status": "doing", "tier": t["tier"], "effort": t.get("effort", "high"), "role": worker_role(t), "permissions": perms, "agent": t.get("agent"), "next": nxt}


def cmd_agent(args) -> dict:
    """记下派给这个任务的 worker 编号，中断恢复时可以找它接着做。"""
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        guard_dispatcher(prj, data, t, actor, False)
        t["agent"] = args.agent_id.strip()
        prj.save(data)
        prj.log(actor["label"], "agent", task=t["id"], agent=t["agent"])
    say(f"{t['id']} 的 worker：{t['agent']}")
    return {"ok": True, "id": t["id"], "agent": t["agent"]}


def cmd_submit(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        guard_dispatcher(prj, data, t, actor, args.force)
        if t["status"] != "doing":
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，只有进行中的才能送审。")
        path = prj.report(t["id"])
        raw = read_block(path, "report")
        info = validate_report(raw, t["id"], path)
        if raw.get("status") != "done":
            raise UserError(
                f"交付报告的 status 是 {raw.get('status')}，不能送审。"
                "做完了把报告改成 done 再 submit；做不了就 block；要权限就 hold。"
            )
        uncovered = [x for x in info["used"] if not perm_covers(eff_perms(t, prj.policy), x)]
        t["status"] = "review"
        if uncovered:
            add_note(t, "wf", "报告里用到了许可之外的权限（送审时发现，等 debugger 核对）：" + "；".join(x["what"] for x in uncovered))
        sync_groups(data)
        prj.save(data)
        prj.log(actor["label"], "submit", task=t["id"], **{"from": "doing", "to": "review"})
        nxt = render_all(prj, data)
    say(f"{t['id']}：进行中 → 待审查。派 dev-team-debugger 审查第 {t['review_round'] + 1} 轮。")
    if uncovered:
        say("提醒：交付报告列出的权限里，这几条不在许可范围内，让 debugger 重点核对：" + "；".join(x["what"] for x in uncovered))
    return {"ok": True, "id": t["id"], "status": "review", "round": t["review_round"] + 1, "uncovered_permissions": uncovered, "next": nxt}


def is_abs_path(p: str) -> bool:
    return p.startswith("/") or bool(re.match(r"^[A-Za-z]:[\\/]", p)) or os.path.isabs(p)


def checkpoint(prj: Project, data: dict, task: dict, report: dict) -> dict:
    """存档点：没有别的任务在做就全部提交；否则只提交这个任务的文件。"""
    info = {"committed": False, "reason": "", "scope": ""}
    if prj.cfg.get("commit") == "none":
        info["reason"] = "配置为不提交"
        return info
    if not in_git(prj):
        info["reason"] = "项目不是 git 仓库"
        return info
    if not any(t["status"] in ACTIVE for t in leaves_of(data["tasks"])):
        r = git(prj, "add", "-A", "--", ".")
        info["scope"] = "全部改动"
    else:
        files = [norm_path(f) for f in report.get("changed_files", []) if str(f).strip()]
        files += task_doc_paths(task["id"])
        files += [f"{WF_DIR}/tasks/{task['id']}-review-r{n}.md" for n in range(1, task["review_round"] + 1)]
        files += [f"{WF_DIR}/ARCHITECTURE.md"]
        files = [f for f in dict.fromkeys(files) if f != "." and not f.startswith("../") and not is_abs_path(f)]
        info["scope"] = f"只提交本任务的文件（{len(files)} 个路径）"
        r = git(prj, "add", "-A", "--", *files) if files else None
        if r is None or r.returncode != 0:
            bad = []
            for f in files:
                rr = git(prj, "add", "-A", "--", f)
                if rr is None or rr.returncode != 0:
                    bad.append(f)
            info["skipped_paths"] = bad
    staged = git(prj, "diff", "--cached", "--name-only")
    if staged is None or not staged.stdout.strip():
        info["reason"] = "没有可提交的改动"
        return info
    msg = prj.wf / f".commitmsg-{os.getpid()}"
    body = [
        f"[dev-team] {task['id']} 审查通过（计划 v{data['plan_version']}）",
        "",
        f"大步骤：{task['step']}" + (f"　父任务：{task['parent']}" if task.get("parent") else ""),
        f"小步骤：{task['id']} {task['title']}",
        f"审查轮次：{task['review_round']}",
    ]
    for g in groups_of_tree(data["tasks"]):
        if g["status"] == "done" and task.get("parent") == g["id"] and all(
            x["status"] in SETTLED for x in leaves_of(data["tasks"]) if x.get("parent") == g["id"]
        ):
            body += ["", f"父任务 {g['id']} {g['title']} 的子任务已全部完成。"]
    msg.write_text("\n".join(body) + "\n", encoding="utf-8")
    try:
        r = git(prj, "commit", "-F", str(msg))
    finally:
        try:
            msg.unlink()
        except OSError:
            pass
    if r is None:
        info["reason"] = "git 不可用"
        return info
    if r.returncode != 0:
        info["reason"] = "git commit 失败：" + (r.stdout + r.stderr).strip()[-600:]
        return info
    info.update(committed=True, hash=r.stdout.split()[1] if len(r.stdout.split()) > 1 else "")
    return info


def cmd_pass(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        guard_dispatcher(prj, data, t, actor, args.force)
        if t["status"] not in ("review", "recheck"):
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，只有待审查或待复核的才能 pass。")
        rnd = t["review_round"] + 1
        review_path = prj.review(t["id"], rnd)
        review = read_block(review_path, "review")
        validate_review(review, t["id"], rnd, review_path)
        if review["verdict"] != "pass":
            raise UserError(
                f"审查报告 {review_path.name} 的结论是 reject，不能 pass。用 reject 命令记账，或者让 debugger 重新审查。"
            )
        path = prj.report(t["id"])
        raw = read_block(path, "report")
        info = validate_report(raw, t["id"], path)
        docs_needed = raw.get("doc_impact") not in (None, "none") or bool(raw.get("structure_changed"))
        if review.get("docs_in_sync") is False or (docs_needed and not args.docs_updated):
            need = "交付报告说程序结构或文档有变化" if docs_needed else "审查报告标记文档还没同步"
            raise UserError(
                f"不能 pass：{need}。先把变化写进 ARCHITECTURE.md 或相关文档（共享文档由你这个派发方更新），"
                f"再运行 pass {t['id']} --docs-updated。"
            )
        uncovered = [x for x in info["used"] if not perm_covers(eff_perms(t, prj.policy), x)]
        if uncovered and not args.perms_ok:
            raise UserError(
                "不能 pass：交付报告列出的权限里，这几条不在许可范围内："
                + "；".join(x["what"] for x in uncovered)
                + "。属于越界使用，应当 reject；确认已经补批（permit/decision 有记录）再运行 pass 并加 --perms-ok。"
            )
        before = {g["id"]: g["status"] for g in groups_of_tree(data["tasks"])}
        was = t["status"]
        t.update(status="done", review_round=rnd, finished_at=ts())
        if args.note:
            add_note(t, actor["label"], args.note)
        sync_groups(data)
        group_done = [g for g in groups_of_tree(data["tasks"]) if before.get(g["id"]) != "done" and g["status"] == "done" and t.get("parent") == g["id"]]
        for g in group_done:
            prj.log(actor["label"], "group_done", task=g["id"])
        prj.save(data)
        prj.log(actor["label"], "pass", task=t["id"], **{"from": was, "to": "done"}, round=rnd, docs_updated=bool(args.docs_updated))
        commit = checkpoint(prj, data, t, raw)
        prj.log(actor["label"], "commit", task=t["id"], **commit)
        nxt = render_all(prj, data)
    say(f"{t['id']} {t['title']}：{STATUS_LABEL[was]} → 已完成（审查 {rnd} 轮）。")
    for g in group_done:
        say(f"父任务 {g['id']} {g['title']} 的子任务已全部完成。")
    say("存档点：" + (f"已提交 {commit['hash']}" if commit["committed"] else f"未提交（{commit['reason']}）"))
    if commit.get("skipped_paths"):
        say(f"提醒：交付报告里这些路径加不进去，已跳过：{'、'.join(commit['skipped_paths'][:8])}")
    say(f"下一批：{nxt['message']}")
    return {"ok": True, "id": t["id"], "status": "done", "commit": commit, "groups_done": [g["id"] for g in group_done], "next": nxt}


def cmd_reject(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        guard_dispatcher(prj, data, t, actor, args.force)
        if t["status"] not in ("review", "recheck"):
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，只有待审查或待复核的才能 reject。")
        rnd = t["review_round"] + 1
        review_path = prj.review(t["id"], rnd)
        review = read_block(review_path, "review")
        validate_review(review, t["id"], rnd, review_path)
        if review["verdict"] != "reject":
            raise UserError(f"审查报告 {review_path.name} 的结论是 pass，不能 reject。")
        was = t["status"]
        t["review_round"] = rnd
        t["reject_count"] = t.get("reject_count", 0) + 1
        first = (review.get("findings") or [{}])[0].get("problem", "")
        if t["reject_count"] > prj.cfg["max_rejects"]:
            t["status"] = "blocked"
            t["block_reason"] = f"审查打回 {t['reject_count']} 次，超过 {prj.cfg['max_rejects']} 次。最近一次：{first}"
        else:
            t["status"] = "rework"
        if args.note:
            add_note(t, actor["label"], args.note)
        sync_groups(data)
        prj.save(data)
        prj.log(actor["label"], "reject", task=t["id"], **{"from": was, "to": t["status"]}, round=rnd, note=args.note)
        nxt = render_all(prj, data)
    if t["status"] == "blocked":
        say(f"{t['id']}：第 {rnd} 轮审查打回。已经打回 {t['reject_count']} 次，超过 {prj.cfg['max_rejects']} 次，转为「阻塞」。")
        say("停下来，把审查报告里的问题告诉用户，请用户裁决（decide）。")
    else:
        say(f"{t['id']}：第 {rnd} 轮审查打回（累计 {t['reject_count']} 次）→ 打回修改。先 start，再退给原 worker，让它看 {review_path.name}。")
    say(f"下一批：{nxt['message']}")
    return {"ok": True, "id": t["id"], "status": t["status"], "reject_count": t["reject_count"], "next": nxt}


def cmd_decide(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        require_role(actor, "manager")
        data = prj.load()
        t = get_task(data, args.id)
        if t["status"] != "blocked":
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，只有阻塞的才需要裁决。")
        if not args.note:
            raise UserError("裁决必须用 --note 写下用户的原话或意思。")
        if args.action == "fix":
            t["status"] = "rework"
            t["block_reason"] = None
        elif args.action == "skip":
            t["status"] = "skipped"
            t["finished_at"] = ts()
        elif args.action == "replan":
            data["plan_change"] = {
                "reason": f"{t['id']} 打回 {t['reject_count']} 次仍不过：{args.note}",
                "by": actor["label"],
                "at": ts(),
                "from_plan_version": data["plan_version"],
            }
            data["phase"] = "replanning"
        elif args.action == "stop":
            data["phase"] = "paused"
        add_note(t, actor["label"], f"用户裁决（{args.action}）：{args.note}")
        sync_groups(data)
        prj.save(data)
        prj.log(actor["label"], "decide", task=t["id"], decision=args.action, note=args.note)
        nxt = render_all(prj, data)
    follow = {
        "fix": "先 start，再退给原 worker 修改（或按用户的意思换人）。",
        "skip": "跳过了。下一批可以接着派。",
        "replan": "进入改计划：给原规划对话发消息并打开它，流程见技能说明的「改计划」。",
        "stop": "项目已暂停。等用户说继续。",
    }[args.action]
    say(f"{t['id']}：裁决为 {args.action}，现在是「{STATUS_LABEL[t['status']]}」。{follow}")
    return {"ok": True, "id": t["id"], "action": args.action, "status": t["status"], "phase": data["phase"], "next": nxt}


def cmd_block(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        guard_dispatcher(prj, data, t, actor, args.force)
        if t["status"] in SETTLED + ("blocked",):
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，不需要 block。")
        was = t["status"]
        t.update(status="blocked", prev_status=was, block_reason=args.reason.strip())
        sync_groups(data)
        prj.save(data)
        prj.log(actor["label"], "block", task=t["id"], **{"from": was, "to": "blocked"}, reason=args.reason)
        nxt = render_all(prj, data)
    say(f"{t['id']}：{STATUS_LABEL[was]} → 阻塞。原因：{args.reason}")
    return {"ok": True, "id": t["id"], "status": "blocked", "next": nxt}


def cmd_unblock(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        require_role(actor, "manager", "lead")
        data = prj.load()
        t = get_task(data, args.id)
        if t["status"] != "blocked":
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，不是阻塞状态。")
        target = t.get("prev_status") if t.get("prev_status") in ("doing", "review", "rework", "recheck", "todo") else "todo"
        t.update(status=target, block_reason=None)
        sync_groups(data)
        prj.save(data)
        prj.log(actor["label"], "unblock", task=t["id"], **{"from": "blocked", "to": target})
        nxt = render_all(prj, data)
    say(f"{t['id']}：阻塞 → {STATUS_LABEL[target]}")
    return {"ok": True, "id": t["id"], "status": target, "next": nxt}


# ---------- 命令：权限申请 ----------


def request_view(t: dict, policy: dict) -> list:
    items = (t.get("perm_request") or {}).get("items") or []
    out = []
    for n, it in enumerate(items, 1):
        out.append(
            {
                "n": n,
                "category": it.get("category"),
                "value": it.get("value"),
                "what": it.get("what", ""),
                "why": it.get("why", ""),
                "approver": approver_for(it.get("category"), it.get("value"), policy),
            }
        )
    return out


def print_request(t: dict, policy: dict) -> list:
    view = request_view(t, policy)
    say(f"{t['id']} {t['title']} 申请权限（{len(view)} 条）：")
    for v in view:
        who = "manager 可以直接批" if v["approver"] == "manager" else "必须问用户"
        cat = f"[{v['category']}{('=' + str(v['value'])) if v['value'] else ''}] " if v["category"] else ""
        say(f"  {v['n']}) {cat}{v['what']}　理由：{v['why'] or '（没写）'}　→ {who}")
    say("批准：wf.py permit {} --approve --by manager|user [--note \"…\"]；拒绝：wf.py permit {} --deny \"理由\"".format(t["id"], t["id"]))
    return view


def cmd_hold(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        guard_dispatcher(prj, data, t, actor, args.force)
        if t["status"] != "doing":
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，只有进行中的才能转入等权限。")
        path = prj.report(t["id"])
        raw = read_block(path, "report")
        info = validate_report(raw, t["id"], path)
        if not info["needs"]:
            raise UserError(f"{path.name} 里没有 needs_permission。让 worker 把要什么、为什么写进去（status 写 need_permission）。")
        t["status"] = "need_perm"
        t["perm_request"] = {"at": ts(), "items": info["needs"]}
        sync_groups(data)
        prj.save(data)
        prj.log(actor["label"], "hold", task=t["id"], **{"from": "doing", "to": "need_perm"})
        nxt = render_all(prj, data)
    view = print_request(t, prj.policy)
    return {"ok": True, "id": t["id"], "status": "need_perm", "request": view, "next": nxt}


def cmd_permit(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        guard_dispatcher(prj, data, t, actor, args.force)
        if t["status"] != "need_perm" or not t.get("perm_request"):
            raise UserError(f"{t['id']} 现在没有待批的权限申请。")
        if args.approve:
            must_user = [v for v in request_view(t, prj.policy) if v["approver"] == "user"]
            if args.by == "manager" and must_user:
                raise UserError(
                    "这几条按配置必须问用户，manager 不能直接批："
                    + "；".join(v["what"] for v in must_user)
                    + "。问过用户以后用 --by user --note 写下用户的原话。"
                )
            if args.by == "user" and not (args.note or "").strip():
                raise UserError("以用户名义批准，必须用 --note 写下用户的原话或意思。")
            items = [dict(x) for x in t["perm_request"]["items"]]
            for x in items:
                cat = x.get("category")
                if cat == "custom" and x.get("value"):
                    x["category"], x["value"] = f"custom:{x['value']}", None
                elif cat and cat not in PERM_FIXED and not str(cat).startswith("custom:"):
                    x["category"] = f"custom:{cat}"
                if x.get("category") in ("outside_read", "outside_write", "credentials") and not x.get("value"):
                    x["value"] = x.get("what")
            t.setdefault("grants", []).append({"at": ts(), "by": args.by, "note": args.note or "", "items": items})
            granted = granted_lines(items)
            add_note(
                t,
                actor["label"],
                f"权限申请已批准（{args.by}）：{'；'.join(granted)}" + (f"。{args.note}" if args.note else ""),
            )
            prj.save(data)
            prj.log(actor["label"], "permit_approve", task=t["id"], by=args.by, note=args.note)
            nxt = render_all(prj, data)
            say(f"{t['id']}：已批准（{args.by}）。把下面这几行加进任务书的「权限」一节：")
            for line in granted:
                say("  " + line)
            say(f"然后 `wf.py start {t['id']}`，再用 send_message 让原 worker 接着做（告诉它批准了什么）。")
            return {"ok": True, "id": t["id"], "decision": "approve", "granted": granted, "next": nxt}
        if args.deny:
            add_note(t, actor["label"], f"权限申请被拒：{args.deny.strip()}")
            t["perm_request"] = None
            t["status"] = "rework"
            sync_groups(data)
            prj.save(data)
            prj.log(actor["label"], "permit_deny", task=t["id"], reason=args.deny.strip())
            nxt = render_all(prj, data)
            say(f"{t['id']}：申请被拒 → 打回修改。先 start，再告诉原 worker：没批准，按不使用它的方式继续；做不了就在报告里写 blocked。")
            return {"ok": True, "id": t["id"], "decision": "deny", "next": nxt}
    view = print_request(t, prj.policy)
    return {"ok": True, "id": t["id"], "status": "need_perm", "request": view}


def granted_lines(items: list) -> list:
    """把批准的申请条目写成人能读的几行，用来加进任务书的"权限"一节。"""
    L = []
    nets = [it["value"] for it in items if it.get("category") == "network" and it.get("value") in NET_RANK]
    if nets:
        L.append("联网：" + PERM_VALUE_LABEL[max(nets, key=lambda v: NET_RANK[v])])
    for key in ("outside_read", "outside_write", "local_heavy", "external", "credentials"):
        vals = [it["value"] for it in items if it.get("category") == key and it.get("value")]
        if vals:
            L.append(PERM_FIXED[key]["label"] + "：" + "、".join(dict.fromkeys(vals)))
    for it in items:
        cat = str(it.get("category") or "")
        if (cat.startswith("custom:") or cat not in PERM_FIXED) and cat != "network":
            L.append("额外许可：" + it.get("what", "") + (f"（{it['why']}）" if it.get("why") else ""))
    return L or ["额外许可：（见批准记录）"]


# ---------- 命令：中断与停止 ----------


def cmd_interrupt(args) -> dict:
    with Lock(open_project(args).wf):
        prj = open_project(args)
        actor = actor_of(prj, args.actor)
        data = prj.load()
        t = get_task(data, args.id)
        guard_dispatcher(prj, data, t, actor, args.force, manager_always=True)
        if t["status"] not in ACTIVE:
            raise UserError(f"{t['id']} 现在是「{STATUS_LABEL[t['status']]}」，不是在做，不需要 interrupt。")
        was = t["status"]
        t.update(status="interrupted", prev_status=was, interrupted_at=ts(), block_reason=None)
        if args.note:
            add_note(t, actor["label"], f"被中断：{args.note}")
        sync_groups(data)
        prj.save(data)
        prj.log(actor["label"], "interrupt", task=t["id"], **{"from": was, "to": "interrupted"}, note=args.note)
        nxt = render_all(prj, data)
    say(f"{t['id']}：{STATUS_LABEL[was]} → 被中断。它的改动留在工作区、没有提交。")
    if nxt["kind"] in ("stop", "stop-finish"):
        say(f"下一步：{nxt['message']}")
    return {"ok": True, "id": t["id"], "status": "interrupted", "next": nxt}


def stop_summary(prj: Project, data: dict) -> str:
    stop = data.get("stop") or {}
    leaves = leaves_of(data["tasks"])
    p = progress_of(leaves)
    how = {"graceful": "收尾停止", "now": "立即停止" + ("（全部）" if stop.get("all") else "")}.get(stop.get("mode"), "停止")
    L = [f"停止汇报（{how}）", f"- 停止时间：{stop.get('finished_at') or stop.get('at', '')}", f"- 原因（用户原话）：{stop.get('reason', '')}",
         f"- 进度：已完成 {p['done']} / 共 {p['total']}"]
    interrupted = sorted([t for t in leaves if t["status"] == "interrupted"], key=sortkey)
    waiting = sorted([t for t in leaves if t["status"] == "need_perm"], key=sortkey)
    blocked = sorted([t for t in leaves if t["status"] == "blocked"], key=sortkey)
    if interrupted:
        dirty = git_dirty(prj) if in_git(prj) else []
        L.append("- 被中断、做了一半的：" + "、".join(f"{t['id']} {t['title']}" for t in interrupted))
        if dirty:
            L.append(f"  这些未提交的改动留在工作区（git status 可见，共 {len(dirty)} 处）。想收起来可以让 manager 做 git stash。")
    if waiting:
        L.append("- 等权限、还没批的：" + "、".join(f"{t['id']} {t['title']}" for t in waiting))
    if blocked:
        L.append("- 阻塞、等你裁决的：" + "、".join(f"{t['id']} {t['title']}" for t in blocked))
    L.append("- 恢复：在总调度对话里说「继续」。被中断的任务会优先列出，让 worker 接着做。")
    return "\n".join(L)


def cmd_stop(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        actor = actor_of(prj, args.actor)
        data = prj.load()
        leaves = leaves_of(data["tasks"])
        if args.finish:
            require_role(actor, "manager")
            if data["phase"] != "stopping":
                raise UserError("现在不在停止流程里，不需要 finish。")
            busy = [t for t in leaves if t["status"] in ACTIVE]
            if busy:
                raise UserError(
                    "还有任务在跑，不能结束停止流程：", {"problems": [{"message": f"{t['id']}：{STATUS_LABEL[t['status']]}"} for t in busy]}
                )
            stop = data.get("stop") or {}
            data["resume_phase"] = stop.get("from_phase") if stop.get("from_phase") in ("executing", "replanning", "planning") else "executing"
            stop["finished_at"] = ts()
            data["phase"] = "paused"
            prj.save(data)
            prj.log(actor["label"], "stop_finish")
            nxt = render_all(prj, data)
            summary = stop_summary(prj, data)
            kind = "finished"
        else:
            require_role(actor, "manager", "lead", "planner")
            if data["phase"] == "paused":
                raise UserError("项目已经是暂停状态。")
            if data["phase"] == "done":
                raise UserError("项目已经收尾，没有在跑的东西。")
            if not (args.note or "").strip():
                raise UserError("停止必须用 --note 写下用户的原话。")
            if args.all:
                args.mode = "now"  # "全部停止"一定是立即停止
            cur = data.get("stop") or {}
            if data["phase"] == "stopping" and cur.get("mode") == args.mode and not (args.all and not cur.get("all")):
                raise UserError(f"已经在{PHASE_LABEL['stopping']}了（{cur.get('mode')}），照 `wf.py next` 的指示接着做。")
            from_phase = data["phase"]
            data["stop"] = {
                "mode": args.mode,
                "all": bool(args.all),
                "at": ts(),
                "by": actor["label"],
                "reason": args.note.strip(),
                "from_phase": from_phase,
            }
            if from_phase in ("planning", "replanning") and not any(t["status"] in ACTIVE for t in leaves):
                data["phase"] = "paused"
                data["resume_phase"] = from_phase
                data["stop"]["finished_at"] = ts()
                kind = "paused-directly"
            else:
                data["phase"] = "stopping"
                kind = "stopping"
            prj.save(data)
            prj.log(actor["label"], "stop", mode=args.mode, all=bool(args.all), note=args.note.strip())
            nxt = render_all(prj, data)
            summary = None
    if kind == "finished":
        say(summary)
        return {"ok": True, "phase": "paused", "summary": summary, "next": nxt}
    how = {"graceful": "收尾停止", "now": "立即停止" + ("（全部）" if args.all else "")}[args.mode]
    say(f"已记录：{how}。原因：{(args.note or '').strip()}")
    if kind == "paused-directly":
        say("当前没有在执行的任务，项目直接转为暂停。")
        say(stop_summary(prj, data))
        return {"ok": True, "phase": "paused", "summary": stop_summary(prj, data), "next": nxt}
    say(f"下一步：{nxt['message']}")
    if actor["role"] == "manager":
        if args.mode == "graceful":
            say("做法：给名单上的 worker 发收尾消息；通知各牵头对话；它们结束后照常送审提交；全部停下后 `wf.py stop --finish`。")
        else:
            say("做法：对「立即停掉」名单逐个 interrupt_agent 停掉它的 worker，再 `wf.py interrupt <编号>`；放行名单照常走完审查提交；通知各牵头对话和规划对话；全部停下后 `wf.py stop --finish`。")
    else:
        manager = next((s for s in prj.load_sessions() if s.get("role") == "manager" and s.get("status", "active") == "active"), None)
        say("本对话：处理自己范围内的任务（见上面的名单），然后通知总调度对话做全局收尾。" + (f"总调度对话编号：{manager['id']}" if manager else ""))
    return {"ok": True, "phase": data["phase"], "stop": data.get("stop"), "next": nxt}


# ---- (continued 4) ----
# ---------- 命令：查看与恢复 ----------


def cmd_next(args) -> dict:
    prj = open_project(args)
    data = prj.load()
    dispatch = {s["id"]: s["dispatch"] for s in data["steps"]}
    scope = None
    if args.step or args.group:
        group = args.group or None
        step = args.step
        if group:
            g = next((x for x in data["tasks"] if x.get("kind") == "group" and x["id"] == group), None)
            if g is None:
                raise UserError(f"没有编号为 {group} 的父任务。")
            if step and step != g["step"]:
                raise UserError(f"父任务 {group} 属于大步骤 {g['step']}，不是 {step}。")
            step = g["step"]
        if step not in dispatch:
            raise UserError(f"没有编号为 {step} 的大步骤。")
        scope = {"step": step, "group": group}
    nxt = compute_next(data, prj.cfg, prj.load_sessions(), scope)
    say(nxt["message"])
    for it in nxt["batch"]:
        bits = [it["tier_label"], it["step"]]
        if it.get("parent"):
            bits.append(f"父任务 {it['parent']}")
        if it.get("parallel_group"):
            bits.append(f"并行组 {it['parallel_group']}")
        if it["reject_count"]:
            bits.append(f"已打回 {it['reject_count']} 次")
        if it.get("interrupt") == "critical":
            bits.append("难收拾")
        bits.append(f"用 {it['role']}")
        say(f"  {it['id']} {it['title']}｜" + "｜".join(bits))
    say("接下来：" + next_hint(nxt))
    return nxt


def cmd_status(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        data = prj.load()
        nxt = render_all(prj, data)
    text = read_text(prj.wf / "STATE.md")
    say(text.rstrip())
    return {"state": text, "next": nxt}


RESUME_ORDER = {
    "review": 0,
    "rework": 1,
    "recheck": 2,
    "need_perm": 3,
    "blocked": 4,
    "interrupted": 5,
    "doing": 6,
    "todo": 7,
}


def resume_advice(prj: Project, t: dict, by_id: dict) -> str:
    tid, st = t["id"], t["status"]
    stamp = f"（{t.get('interrupted_at', '')[:16].replace('T', ' ')}）" if t.get("interrupted_at") else ""
    if st == "interrupted":
        if t.get("agent"):
            return (
                f"上次停止时被中断{stamp}，可能留有部分改动。先 start，再用 send_message 让原 worker {t['agent']} 接着做；"
                "它已经不在就重新派一个，让 worker 先看 git 改动和已有报告，接着做或先复原，别重做"
            )
        return f"上次停止时被中断{stamp}，可能留有部分改动。重新派发（start），让 worker 先看 git 改动和已有报告，接着做或先复原，别重做"
    if st == "need_perm":
        items = (t.get("perm_request") or {}).get("items") or []
        return "等权限：" + "；".join(str(i.get("what", "")) for i in items) + "。用 `wf.py permit` 处理：manager 可批的直接批，否则问用户"
    if st == "doing":
        if prj.report(tid).exists():
            try:
                raw = read_block(prj.report(tid), "report")
                validate_report(raw, tid, prj.report(tid))
            except UserError as exc:
                return f"交付报告格式有问题（{exc.message}）。重新派发，让 worker 把报告改对。"
            if raw["status"] == "done":
                return "交付报告已写完（done）但没送审。核对报告后 submit，再派 debugger。"
            if raw["status"] == "need_permission":
                return "worker 在报告里申请了权限。用 hold 转入等权限，再 permit 处理。"
            if raw["status"] == "blocked":
                return "worker 在报告里说被卡住了。读报告里的原因，告诉用户，再决定 block 还是重新派发。"
            return "做了一半（报告是 partial）。重新派发（start），让 worker 先读交付报告和 git 改动，接着做。"
        dirty = git_dirty(prj, *(t.get("touches") or []))
        if not t.get("touches") and dirty == []:
            dirty = git_dirty(prj)
        state = f"发现 {len(dirty)} 处未提交改动" if dirty else "没发现相关改动"
        who = f"先用 send_message 问原 worker {t['agent']} 还在不在；" if t.get("agent") else ""
        return f"没写交付报告，{state}。{who}重新派发（start），让 worker 先看 git 改动再动手，别重做"
    if st == "review":
        rnd = t["review_round"] + 1
        path = prj.review(tid, rnd)
        if path.exists():
            try:
                verdict = read_block(path, "review").get("verdict")
            except UserError:
                verdict = "格式有问题"
            return f"已有第 {rnd} 轮审查报告（结论：{verdict}）。核对后 pass 或 reject；格式有问题就让 debugger 重写。"
        return f"还没有第 {rnd} 轮审查报告。派 dev-team-debugger 审查。"
    if st == "rework":
        return f"被打回了。先 start，再派 worker，让它看 {tid}-review-r{t['review_round']}.md。"
    if st == "recheck":
        return "上游重做过。派 dev-team-debugger 快速复核，再 pass 或 reject。"
    if st == "blocked":
        return f"等用户裁决（decide）。原因：{t.get('block_reason', '')}"
    unsat = [d for d in t["deps_expanded"] if by_id[d]["status"] not in SETTLED]
    return ("等前置完成：" + "、".join(unsat)) if unsat else "可以派发。"


def cmd_resume(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        data = prj.load()
        nxt = render_all(prj, data)
    sessions = prj.load_sessions()
    leaves = leaves_of(data["tasks"])
    by_id = {t["id"]: t for t in leaves}
    p = progress_of(leaves)
    unfinished = sorted([t for t in leaves if t["status"] not in SETTLED], key=lambda t: (RESUME_ORDER.get(t["status"], 9), natkey(t["id"])))
    L = [
        "# 恢复简报",
        "",
        f"- 生成时间：{ts()}",
        f"- 阶段：{PHASE_LABEL.get(data['phase'], data['phase'])}",
        f"- 计划版本：v{data['plan_version']}",
        f"- 进度：已完成 {p['done']} / 共 {p['total']}",
        "",
    ]
    if data.get("stop"):
        L += ["## 上次停止", ""] + stop_lines(prj, data) + [""]
    if data["phase"] == "paused":
        target = data.get("resume_phase") or ("executing" if leaves else "planning")
        L += ["## 先做的事", "", f"- 项目是暂停状态。确认可以继续后，manager 运行 `wf.py phase-set resume`（会回到{PHASE_LABEL.get(target, target)}）。", ""]
    L += [f"## 没做完的小步骤（{len(unfinished)} 个）", ""]
    for t in unfinished:
        L.append(f"- {t['id']} {t['title']}｜{STATUS_LABEL[t['status']]}｜{resume_advice(prj, t, by_id)}")
    if not unfinished:
        L.append("- 没有了，全部完成。")
    partial_groups = [g for g in groups_of_tree(data["tasks"]) if g["status"] not in SETTLED]
    if partial_groups:
        L += ["", "## 没完成的父任务", ""]
        for g in partial_groups:
            kids = [by_id[c] for c in g.get("children", []) if c in by_id]
            lead = lead_for(sessions, g["step"], g["id"])
            L.append(
                f"- {g['id']} {g['title']}｜{sum(1 for k in kids if k['status'] in SETTLED)}/{len(kids)}｜牵头对话："
                + (lead["id"] if lead else "还没开（next 会提示开）")
            )
    L += ["", "## 下一批", "", f"- {nxt['message']}", "", "## 对话登记（要逐个核对还在不在）", ""]
    listed = False
    for s in sessions:
        if s.get("status", "active") == "active":
            listed = True
            scope = s.get("step") or "—"
            if s.get("group"):
                scope = f"{s['step']}/父任务 {s['group']}"
            L.append(f"- {s.get('role')}｜{scope}｜{s.get('id')}｜{s.get('title', '')}")
    if not listed:
        L.append("- 没有登记任何在用的对话")
    L += ["", "## 恢复时要做的", "", "1. 本对话先 session-register 重新登记。"]
    L.append("2. 核对上面每个对话是否还在、是否空闲。不在的就重开（牵头对话：next 会提示；规划对话：按技能说明）。")
    L.append("3. 按上面每个小步骤的建议处理。被中断的优先：能找到原 worker 就让它接着做。")
    text = "\n".join(L) + "\n"
    say(text.rstrip())
    return {"report": text, "next": nxt}


def run_doctor(prj: Project) -> list:
    problems = []

    def add(level, message):
        problems.append({"level": level, "message": message})

    data = prj.load()
    leaves = leaves_of(data["tasks"])
    # 1 任务树自洽
    errors, _, _ = validate_plan({"steps": data["steps"], "tasks": data["tasks"]}, prj.cfg, prj.policy)
    for e in errors:
        add("error", f"任务树不自洽 [{e['code']}]：{e['message']}")
    # 2 文档齐全
    for t in leaves:
        tid = t["id"]
        if t["status"] != "todo" and not prj.brief(tid).exists():
            add("error", f"{tid} 派发过，但缺少任务书 tasks/{tid}-brief.md")
        if t["status"] not in ("todo", "doing") or prj.report(tid).exists():
            try:
                validate_report(read_block(prj.report(tid), "report"), tid, prj.report(tid))
            except UserError as exc:
                add("error", f"{tid} 的交付报告有问题：{exc.message}")
        for n in range(1, t["review_round"] + 1):
            if not prj.review(tid, n).exists():
                add("error", f"{tid} 缺少第 {n} 轮审查报告 tasks/{tid}-review-r{n}.md")
    # 3 每一版计划的文件
    for v in range(1, data["plan_version"] + 1):
        for suffix in (".md", "-tasks.json", "-topology.md", "-explain.md"):
            if not (prj.plans / f"plan-v{v}{suffix}").exists():
                add("error", f"计划 v{v} 缺少 plans/plan-v{v}{suffix}")
        if not (prj.plans / f"plan-v{v}-audit.md").exists():
            add("warn", f"计划 v{v} 没有审查报告 plans/plan-v{v}-audit.md")
    # 4 改了结构就要更新 ARCHITECTURE.md
    arch = prj.wf / "ARCHITECTURE.md"
    for t in leaves:
        if t["status"] not in ("done", "recheck") or not prj.report(t["id"]).exists():
            continue
        try:
            raw = read_block(prj.report(t["id"]), "report")
        except UserError:
            continue
        if (raw.get("structure_changed") or raw.get("doc_impact") == "architecture") and arch.stat().st_mtime < prj.report(t["id"]).stat().st_mtime:
            add("error", f"{t['id']} 改了程序结构，但 ARCHITECTURE.md 在那之后没有更新过")
    # 5 用了许可之外的权限
    for t in leaves:
        if not prj.report(t["id"]).exists():
            continue
        try:
            info = validate_report(read_block(prj.report(t["id"]), "report"), t["id"], prj.report(t["id"]))
        except UserError:
            continue
        eff = eff_perms(t, prj.policy)
        uncovered = [x["what"] for x in info["used"] if not perm_covers(eff, x)]
        if uncovered and t["status"] in SETTLED + ("review", "recheck"):
            add("warn", f"{t['id']} 的交付报告列出了许可之外的权限：{'；'.join(uncovered)}。确认当时是否补批过（grants、decisions.md）")
    # 6 对话登记
    sessions = prj.load_sessions()
    for sid, n in Counter(s.get("id") for s in sessions).items():
        if n > 1:
            add("error", f"sessions.json 里对话 {sid} 登记了 {n} 次")
    step_ids = {s["id"] for s in data["steps"]}
    group_ids = {g["id"] for g in groups_of_tree(data["tasks"])}
    for s in sessions:
        if s.get("status", "active") != "active":
            continue
        if s.get("role") == "lead":
            if s.get("step") not in step_ids:
                add("warn", f"牵头对话 {s.get('id')} 负责的大步骤 {s.get('step')} 已经不在计划里")
            elif s.get("group") and s["group"] not in group_ids:
                add("warn", f"牵头对话 {s.get('id')} 负责的父任务 {s.get('group')} 已经不在计划里")
            else:
                mine = [t for t in leaves if t["step"] == s.get("step") and (t.get("parent") or None) == (s.get("group") or None)]
                if s.get("group"):
                    mine = [t for t in mine if t.get("parent") == s["group"]]
                elif any(t.get("parent") for t in leaves if t["step"] == s.get("step")):
                    mine = [t for t in mine if not t.get("parent")]
                if mine and all(t["status"] in SETTLED for t in mine):
                    add("warn", f"牵头对话 {s.get('id')} 负责的任务已全部完成，可以关闭")
    if data["phase"] not in ("done", "planning") and not any(
        s.get("role") == "manager" and s.get("status", "active") == "active" for s in sessions
    ):
        add("warn", "没有登记在用的总调度对话")
    # 7 git
    if in_git(prj):
        if not any(t["status"] in ACTIVE for t in leaves):
            dirty = git_dirty(prj)
            if dirty:
                add("warn", f"没有进行中的任务，但工作区有 {len(dirty)} 处未提交改动。可能是做了一半的，或者存档提交失败了。")
    else:
        add("info", "项目不是 git 仓库，没有存档点")
    # 8 审查是不是真的做了（送审到出结论不足 30 秒）
    pending = {}
    for e in prj.journal_entries():
        if e.get("action") == "submit":
            pending[e.get("task")] = e.get("at")
        elif e.get("action") in ("pass", "reject") and e.get("task") in pending:
            try:
                seconds = (parse_ts(e["at"]) - parse_ts(pending.pop(e.get("task")))).total_seconds()
            except (ValueError, TypeError, KeyError):
                continue
            if seconds < 30:
                add("warn", f"{e.get('task')} 从送审到出审查结论只用了 {int(seconds)} 秒，审查可能没有真正做")
    # 9 卡住的任务
    stop = data.get("stop") or {}
    for t in leaves:
        if t["status"] == "doing":
            mins = minutes_since(t.get("started_at"))
            if data["phase"] == "stopping" and mins > prj.cfg["stop_grace_minutes"]:
                add("warn", f"{t['id']} 收尾停止已超过 {prj.cfg['stop_grace_minutes']} 分钟还没停，强制停掉并 interrupt")
            elif mins > 180:
                add("warn", f"{t['id']} 已经「进行中」{mins / 60:.1f} 小时，worker 可能早就中断了。核对后重新派发或 block")
        if t["status"] == "need_perm" and minutes_since((t.get("perm_request") or {}).get("at")) > 30:
            add("warn", f"{t['id']} 等权限已经超过 30 分钟，用 permit 处理")
    if data["phase"] == "stopping" and not any(t["status"] in ACTIVE for t in leaves):
        add("info", "都已停下。运行 `wf.py stop --finish` 转为暂停并出停止汇报")
    return problems


def cmd_doctor(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        data = prj.load()
        render_all(prj, data)
        problems = run_doctor(prj)
    label = {"error": "错误", "warn": "提醒", "info": "说明"}
    for p in problems:
        say(f"[{label[p['level']]}] {p['message']}")
    errors = sum(1 for p in problems if p["level"] == "error")
    if not problems:
        say("体检通过：没有发现问题。")
    say(f"合计：{errors} 个错误，{sum(1 for p in problems if p['level'] == 'warn')} 个提醒。")
    if errors:
        raise UserError(f"体检发现 {errors} 个错误，先修再继续。", {"problems": problems})
    return {"ok": True, "problems": problems}


def cmd_board(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        render_all(prj, prj.load())
    path = prj.wf / "board.html"
    if args.open:
        import webbrowser

        webbrowser.open(path.resolve().as_uri())
        say(f"已在浏览器打开 {path}")
    else:
        say(f"看板已重画：{path}")
    return {"ok": True, "path": str(path)}


# ---------- 命令：阶段、改计划、流水、权限策略 ----------


def cmd_phase_set(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        actor = actor_of(prj, args.actor)
        require_role(actor, "manager")
        data = prj.load()
        target = args.phase
        if target == "resume":
            leaves = leaves_of(data["tasks"])
            target = data.get("resume_phase") or ("executing" if data["plan_version"] >= 1 and leaves else "planning")
        if target == "stopping":
            raise UserError("停止流程用 stop 命令发起，不要直接把阶段设成停止中。")
        if target == data["phase"]:
            raise UserError(f"项目已经在{PHASE_LABEL[target]}阶段，不用再设。")
        if target == "executing" and (data["plan_version"] < 1 or not leaves_of(data["tasks"])):
            raise UserError("还没有导入任务树，不能进入执行。")
        was = data["phase"]
        data["phase"] = target
        if target == "executing" and was == "replanning":
            data["plan_change"] = None
        if was == "paused" and target in ("executing", "planning", "replanning"):
            data["stop"] = None
            prj.log(actor["label"], "resume", **{"from": "paused", "to": target})
        prj.save(data)
        prj.log(actor["label"], "phase", **{"from": was, "to": target})
        nxt = render_all(prj, data)
    say(f"阶段：{PHASE_LABEL.get(was, was)} → {PHASE_LABEL[target]}")
    say(f"下一批：{nxt['message']}")
    return {"ok": True, "phase": target, "next": nxt}


def cmd_replan(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        actor = actor_of(prj, args.actor)
        require_role(actor, "manager", "lead", "planner")
        data = prj.load()
        data["plan_change"] = {
            "reason": args.reason.strip(),
            "by": actor["label"],
            "at": ts(),
            "from_plan_version": data["plan_version"],
        }
        was = data["phase"]
        data["phase"] = "replanning"
        prj.save(data)
        prj.log(actor["label"], "replan", reason=args.reason)
        nxt = render_all(prj, data)
    say(f"已发起改计划（{PHASE_LABEL.get(was, was)} → 改计划中），现在不派发任何任务。")
    say("接下来：暂停受影响的牵头对话，给规划对话发消息并打开它。")
    return {"ok": True, "phase": "replanning", "next": nxt}


def cmd_log(args) -> dict:
    prj = open_project(args)
    prj.log(actor_of(prj, args.actor)["label"], "note", task=args.id or "-", text=args.text)
    say("已记入流水。")
    return {"ok": True}


APPROVE_KEY_LABEL = {
    "network-install": "联网装依赖",
    "network-full": "任意联网",
    "outside-read": "读工作区外",
    "outside-write": "写工作区外",
    "local-heavy": "本机高影响操作",
    "external": "对外或不可逆",
    "credentials": "凭据",
}


def cmd_perms(args) -> dict:
    """写任务书之前，把要用的信息和这个任务的许可打印出来（只读）。"""
    prj = open_project(args)
    data = prj.load()
    t = get_task(data, args.id)
    perms = perm_lines(eff_perms(t, prj.policy))
    tier = TIER_LABEL.get(t["tier"], "") + ("（深度思考）" if t.get("effort") == "max" else "")
    head = f"{t['id']} {t['title']}｜{tier}｜{t['step']}" + (f"｜父任务 {t['parent']}" if t.get("parent") else "")
    say(head)
    say(f"派发时用：{worker_role(t)}")
    say(f"目标：{t['goal']}")
    say("验收标准：" + "；".join(t["acceptance"]))
    say("涉及范围：" + ("、".join(t.get("touches", [])) or "没写"))
    if t["depends_on"]:
        say("必须先完成：" + "、".join(t["depends_on"]))
    if t.get("interrupt") == "critical":
        say(f"难收拾（立即停止时放行到完成）：{t.get('why_critical') or '没写原因'}")
    if t.get("why_heavy"):
        say(f"为什么标重：{t['why_heavy']}")
    if t.get("notes"):
        say(f"最近一条记录：{t['notes'][-1]['text']}")
    say("任务书的「权限」一节照抄下面这段：")
    for line in perms:
        say("  " + line)
    say("  " + perm_footer())
    return {"ok": True, "id": t["id"], "permissions": perms, "footer": perm_footer()}


def cmd_policy(args) -> dict:
    prj = open_project(args)
    pol = prj.policy
    say(f"权限策略（{prj.wf / 'permissions.json'}，改完对之后派发的任务生效）：")
    say("所有 worker 的基础许可：")
    for line in perm_lines(pol["defaults"]):
        say("  " + line)
    say("worker 运行中申请时，manager 可以直接批的：")
    keys = [APPROVE_KEY_LABEL.get(k, f"自定义类别 {k[7:]}") for k in pol["manager_may_approve"]]
    say("  " + ("、".join(keys) if keys else "无（全部问用户）"))
    say("必须问用户的：")
    keys = [APPROVE_KEY_LABEL.get(k, f"自定义类别 {k[7:]}") for k in pol["always_ask_user"]]
    say("  " + ("、".join(keys) if keys else "无"))
    if pol["custom_categories"]:
        say("自定义类别：")
        for name, spec in pol["custom_categories"].items():
            say(f"  {name}：{spec.get('label', name)}（{'manager 可批' if spec.get('approver') == 'manager' else '问用户'}）")
    else:
        say("自定义类别：没有（需要时在 custom_categories 里加）")
    return {"ok": True, "policy": pol}


# ---------- 命令：对话登记 ----------


def cmd_session_register(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        actor = actor_of(prj, args.actor)
        sid = args.id or actor["id"]
        if not sid:
            raise UserError("拿不到当前会话的编号（环境变量 DSH_SESSION_ID 为空）。用 --id 指定。")
        if args.role not in ("manager", "planner", "lead"):
            raise UserError("--role 只能是 manager、planner、lead。")
        data = prj.load()
        group = args.group or None
        if args.role == "lead":
            if group:
                g = next((x for x in data["tasks"] if x.get("kind") == "group" and x["id"] == group), None)
                if g is None:
                    raise UserError(f"没有编号为 {group} 的父任务。")
                if args.step and args.step != g["step"]:
                    raise UserError(f"父任务 {group} 属于大步骤 {g['step']}，不是 {args.step}。")
                step = g["step"]
            else:
                step = args.step
                if not step:
                    raise UserError("登记牵头对话必须用 --step 指定负责哪个大步骤；负责父任务用 --group 指定父任务编号。")
                if step not in {s["id"] for s in data["steps"]}:
                    raise UserError(f"没有编号为 {step} 的大步骤。")
        else:
            step = args.step
        project = data["project"]
        default_title = {
            "manager": f"总调度｜{project}",
            "planner": f"规划｜{project}",
            "lead": f"牵头｜{project}｜{group or step}",
        }[args.role]
        sessions = prj.load_sessions()
        for s in sessions:
            same_job = s.get("role") == args.role and (args.role != "lead" or (s.get("step"), s.get("group") or None) == (step, group))
            if same_job and s.get("id") != sid and s.get("status", "active") == "active":
                s["status"] = "replaced"
        entry = next((s for s in sessions if s.get("id") == sid), None)
        created = entry is None
        if entry is None:
            entry = {"id": sid, "registered_at": ts()}
            sessions.append(entry)
        entry.update(role=args.role, step=step, group=group, title=args.title or default_title, status="active")
        prj.save_sessions(sessions)
        prj.log(actor["label"], "session_register", session=sid, role=args.role, step=step, group=group)
        render_all(prj, data)
    say(f"已登记：{args.role}{'（' + (group or step or '') + '）' if (group or step) else ''}　对话 {sid}")
    say(f"请把这个对话的标题改成：{entry['title']}")
    if args.role == "lead":
        say(f"接下来：`wf.py next --step {step}" + (f" --group {group}`" if group else "`") + " 看自己范围内该做什么。")
    return {"ok": True, "id": sid, "role": args.role, "step": step, "group": group, "title": entry["title"], "created": created}


def cmd_session_update(args) -> dict:
    prj = open_project(args)
    with Lock(prj.wf):
        actor = actor_of(prj, args.actor)
        if args.id != actor["id"]:
            require_role(actor, "manager")
        if args.status and args.status not in ("active", "closed", "replaced"):
            raise UserError("--status 只能是 active、closed、replaced。")
        sessions = prj.load_sessions()
        entry = next((s for s in sessions if s.get("id") == args.id), None)
        if entry is None:
            raise UserError(f"sessions.json 里没有对话 {args.id}。")
        if args.status:
            entry["status"] = args.status
        if args.title:
            entry["title"] = args.title
        prj.save_sessions(sessions)
        prj.log(actor["label"], "session_update", session=args.id, status=args.status)
        render_all(prj, prj.load())
    say(f"已更新对话 {args.id}：" + (f"状态 {args.status}" if args.status else "") + (f"　标题 {args.title}" if args.title else ""))
    return {"ok": True, "id": args.id}


def cmd_session_list(args) -> dict:
    prj = open_project(args)
    sessions = prj.load_sessions()
    if sessions:
        say("| 角色 | 范围 | 对话编号 | 标题 | 状态 |")
        say("|---|---|---|---|---|")
        for s in sessions:
            scope = s.get("step") or "—"
            if s.get("group"):
                scope = f"{s.get('step')}/父任务 {s.get('group')}"
            say(f"| {s.get('role', '')} | {scope} | {s.get('id', '')} | {s.get('title', '')} | {s.get('status', '')} |")
    else:
        say("还没有登记任何对话。")
    return {"ok": True, "sessions": sessions}


# ---------- 命令：安装与自检角色文件 ----------


def agents_dir(scope: str, explicit_root: str | None) -> Path:
    # DSH 适配：不再向 ~/.zcode/agents 安装角色文件（DSH 没有该机制）。
    # 保留此函数供 check 使用；角色说明由派发方在派 worker 时写进 subagent 的 prompt。
    override = os.environ.get("DEV_TEAM_AGENTS_DIR")
    if override:
        return Path(override)
    home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home())
    return home / ".dsh" / "skills" / "dev-team" / "roles"


def render_role(source: str, plan_key: str) -> str:
    plan = PLANS[plan_key]
    text = (
        source.replace("__PROVIDER__", plan["provider"])
        .replace("__MODEL_STRONG__", plan["strong"])
        .replace("__MODEL_STANDARD__", plan["standard"])
        .replace("__MODEL_FLASH__", plan["flash"])
    )
    return text.rstrip("\n") + f"\n\n<!-- dev-team-role v{VERSION} plan={plan_key} -->\n"


def installed_plan(args) -> str:
    """当前用的是哪个套餐：以 --plan 为准；没给就看项目 config 的 model_plan；再看角色文件标记；都没有按 coding。"""
    if getattr(args, "plan", None):
        return args.plan
    try:
        root = find_root(getattr(args, "root", None))
        cfg = read_json(root / WF_DIR / "config.json")
        if cfg.get("model_plan") in PLANS:
            return cfg["model_plan"]
    except (OSError, UserError):
        pass
    try:
        path = agents_dir("user", getattr(args, "root", None)) / "dev-team-auditor.md"
        m = ROLE_MARKER_RE.search(read_text(path))
        if m and m.group(2) in PLANS:
            return m.group(2)
    except (OSError, UserError):
        pass
    return "coding"


def cmd_models(args) -> dict:
    """打印各类角色用的模型与思考强度（zcode 原版分档，DSH 统一走 qoder 路由）。"""
    if getattr(args, "plan", None) and args.plan not in PLANS:
        raise UserError("--plan 只能是：" + "、".join(PLANS))
    key = installed_plan(args)
    plan = PLANS[key]
    efforts = {"light": "low", "mid": "high", "mid_max": "max", "heavy": "high",
               "review": "high", "lead": LEAD_THOUGHT_LEVEL, **plan.get("efforts", {})}
    lead = lead_model_id(key)
    flash_label = MODEL_LABELS.get(plan["flash"], plan["flash"])
    std_label = MODEL_LABELS.get(plan["standard"], plan["standard"])
    say(f"各角色用的模型（套餐 {key}；provider={plan['provider']}）：")
    light_label = MODEL_LABELS.get(plan["light"], plan["light"])
    say(f"  worker 轻              {light_label}（model={plan['light']}）　思考强度 {efforts['light']}")
    say(f"  worker 中              {flash_label}（model={plan['flash']}）　思考强度 {efforts['mid']}；计划里写了 \"effort\": \"max\" 的任务用 {efforts['mid_max']}")
    say(f"  worker 重              {std_label}（model={plan['standard']}）　思考强度 {efforts['heavy']}")
    say(f"  计划审查、代码审查      {std_label}（model={plan['standard']}）　思考强度 {efforts['review']}")
    say(f"  牵头对话（worker 的总调度，不干活只调度）　{std_label}（model={plan['standard']}）　思考强度 {efforts['lead']}")
    say(f"    派发时给 subagent 工具指定：provider={plan['provider']} model={plan['standard']} reasoning_effort={efforts['lead']}")
    say("  规划师：独立 DSH 会话，模型由用户手动选；总调度：就是你在用的这个会话（模型也由用户手动选）")
    return {"ok": True, "plan": key, **plan, "lead_model": lead}


def cmd_setup(args) -> dict:
    # DSH 适配：角色文件不再需要安装到用户级目录——派发 worker 时由派发方把
    # `<技能目录>/roles/<角色>.md` 的路径写进 subagent 的 prompt，worker 自己读。
    # setup 保留为无害的提示命令，兼容旧习惯。
    if args.plan not in PLANS:
        raise UserError("--plan 只能是：" + "、".join(PLANS))
    src = SKILL_DIR / "roles"
    missing = [n for n in ROLE_FILES if not (src / n).exists()]
    if missing:
        raise UserError(f"缺少角色源文件：" + "、".join(missing))
    say("DSH 版 dev-team 无需安装角色文件。")
    say(f"角色说明就位于 {src}，派发 worker 时把对应文件的路径写进 subagent 的 prompt 即可。")
    say(f"模型档位见 `wf.py models`。当前套餐 {args.plan}：{PLANS[args.plan]['provider']}/{PLANS[args.plan]['standard']}")
    return {"ok": True, "plan": args.plan, "roles_dir": str(src)}


def cmd_check(args) -> dict:
    # DSH 适配：不再检查已安装的角色文件（不存在安装机制），改为检查
    # skill 目录自身的完整性（roles 文件、脚本、资产）和运行环境。
    problems, notes = [], []
    if sys.version_info < (3, 8):
        problems.append(f"Python 版本太低（{sys.version.split()[0]}），需要 3.8 以上")
    missing_src = [n for n in ROLE_FILES if not (SKILL_DIR / "roles" / n).exists()]
    missing_src += [n for n in ("SKILL.md", "references/WORKFLOW-README.md", "references/templates.md", "references/permissions.json", "assets/board.html") if not (SKILL_DIR / n).exists()]
    if missing_src:
        problems.append("技能目录缺少文件：" + "、".join(missing_src))
    for extra in ("planner.md", "lead.md"):
        if not (SKILL_DIR / "roles" / extra).exists():
            problems.append(f"技能目录缺少 {extra}（planner / lead 的角色说明）")
    roles = [{"role": f"dev-team-{n[:-3]}", "path": str(SKILL_DIR / "roles" / n), "present": (SKILL_DIR / "roles" / n).exists()} for n in ROLE_FILES]
    try:
        r = subprocess.run(["git", "--version"], capture_output=True, text=True)
        notes.append(r.stdout.strip() if r.returncode == 0 else "git 不可用：项目不会有存档点")
    except OSError:
        notes.append("git 不可用：项目不会有存档点")
    say(f"dev-team（DSH 适配版）{VERSION}，Python {sys.version.split()[0]}")
    say(f"技能目录：{SKILL_DIR}")
    for role in roles:
        say(f"  {role['role']}：{'在' if role['present'] else '缺失'} {role['path']}")
    for n in notes:
        say(f"说明：{n}")
    for p in problems:
        say(f"问题：{p}")
    say("还有一步脚本查不了：根会话的「启用智能体团队协作」开关是否已打开（模型与推理等级菜单里）。")
    ok = not problems
    if not ok:
        say("修复办法：重新安装/更新 ~/.dsh/skills/dev-team 技能目录。")
    return {"ok": ok, "version": VERSION, "roles": roles, "problems": problems, "notes": notes}


# ---------- 命令行入口 ----------


def build_parser() -> argparse.ArgumentParser:
    # --root / --actor / --json 写在子命令前后都可以
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS)
    common.add_argument("--actor", default=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="只输出 JSON")
    parser = argparse.ArgumentParser(
        prog="wf.py",
        parents=[common],
        description="dev-team 记账脚本：任务树、状态流转、权限、停止、存档提交、看板、体检、恢复、角色安装。",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add(name, help_text, func):
        c = sub.add_parser(name, help=help_text, parents=[common])
        c.set_defaults(func=func)
        return c

    c = add("init", "初始化 .workflow/", cmd_init)
    c.add_argument("--name", help="项目名（默认用目录名）")
    c.add_argument("--request", help="用户的需求原话，原样记入 requirements.md")

    c = add("request-add", "往 requirements.md 追加一条需求原话", cmd_request_add)
    c.add_argument("--text", required=True)

    c = add("decision-add", "往 decisions.md 追加一条决策", cmd_decision_add)
    c.add_argument("--question", required=True)
    c.add_argument("--answer", required=True)
    c.add_argument("--decision", help="因此定成了什么")
    c.add_argument("--why", help="为什么这样定")

    c = add("import", "校验任务树；加 --apply 才写入", cmd_import)
    c.add_argument("file", help="plans/plan-vN-tasks.json")
    c.add_argument("--apply", action="store_true")
    c.add_argument("--version", type=int)

    c = add("next", "下一批该派谁（牵头对话用 --step / --group 限定范围）", cmd_next)
    c.add_argument("--step")
    c.add_argument("--group", help="父任务编号")

    c = add("start", "待开始/被打回/等权限/被中断 → 进行中，并输出这个任务的许可", cmd_start)
    c.add_argument("id")
    c.add_argument("--agent", help="派给它的 worker 编号（agentId），中断后可以找它接着做")
    c.add_argument("--note")
    c.add_argument("--force", action="store_true", help="越过「谁可以派发」的检查，必须同时写 --note")

    c = add("agent", "记下某个任务的 worker 编号", cmd_agent)
    c.add_argument("id")
    c.add_argument("agent_id")

    c = add("submit", "进行中 → 待审查（要有交付报告）", cmd_submit)
    c.add_argument("id")
    c.add_argument("--force", action="store_true")

    c = add("pass", "待审查/待复核 → 已完成，并提交存档点", cmd_pass)
    c.add_argument("id")
    c.add_argument("--docs-updated", action="store_true", help="确认共享文档已经更新")
    c.add_argument("--perms-ok", action="store_true", help="许可之外的权限使用已人工核实并补批")
    c.add_argument("--note")
    c.add_argument("--force", action="store_true")

    c = add("reject", "待审查 → 打回修改；打回超过上限转为阻塞", cmd_reject)
    c.add_argument("id")
    c.add_argument("--note")
    c.add_argument("--force", action="store_true")

    c = add("decide", "处理阻塞的小步骤（只能 manager）", cmd_decide)
    c.add_argument("id")
    c.add_argument("--action", required=True, choices=["fix", "skip", "replan", "stop"])
    c.add_argument("--note", required=True, help="用户的原话或意思")

    c = add("block", "把小步骤标为阻塞", cmd_block)
    c.add_argument("id")
    c.add_argument("--reason", required=True)
    c.add_argument("--force", action="store_true")

    c = add("unblock", "解除阻塞，回到之前的状态", cmd_unblock)
    c.add_argument("id")

    c = add("hold", "进行中 → 等权限（worker 申请了说明之外的权限）", cmd_hold)
    c.add_argument("id")
    c.add_argument("--force", action="store_true")

    c = add("permit", "看权限申请；--approve 批准或 --deny 拒绝", cmd_permit)
    c.add_argument("id")
    c.add_argument("--approve", action="store_true")
    c.add_argument("--deny", help="拒绝的理由")
    c.add_argument("--by", choices=["manager", "user"], default="manager", help="谁批的：manager 直接批，user 表示问过用户")
    c.add_argument("--note", help="以用户名义批准时必填：用户的原话")
    c.add_argument("--force", action="store_true")

    c = add("interrupt", "把在做的小步骤记为被中断（强停了它的 worker 之后用）", cmd_interrupt)
    c.add_argument("id")
    c.add_argument("--note")
    c.add_argument("--force", action="store_true")

    c = add("stop", "停止：--mode graceful 收尾停止 / now 立即停止（--all 连难收拾的也停）；--finish 结束停止流程", cmd_stop)
    c.add_argument("--mode", choices=["graceful", "now"], default="graceful")
    c.add_argument("--all", action="store_true")
    c.add_argument("--finish", action="store_true")
    c.add_argument("--note", help="用户的原话（发起停止时必填）")

    add("status", "显示现状卡（并重画看板）", cmd_status)
    add("resume", "生成恢复简报", cmd_resume)
    add("doctor", "体检：文档齐不齐、状态对不对、有没有越界用权限", cmd_doctor)
    add("board", "重画看板；--open 用浏览器打开", cmd_board).add_argument("--open", action="store_true")
    add("policy", "显示权限策略（permissions.json）", cmd_policy)
    c = add("models", "显示各类角色用的模型，以及新开牵头对话要指定的模型", cmd_models)
    c.add_argument("--plan", help="不填就用已安装角色文件上记的套餐")
    add("perms", "打印写任务书要用的信息和这个任务的许可（只读）", cmd_perms).add_argument("id")

    c = add("phase-set", "设置阶段（只能 manager）；resume 表示回到停止前的阶段", cmd_phase_set)
    c.add_argument("phase", choices=PHASES + ["resume"])

    add("replan", "发起改计划：进入「改计划中」，停止派发", cmd_replan).add_argument("--reason", required=True)
    c = add("log", "往流水里记一条", cmd_log)
    c.add_argument("text")
    c.add_argument("--id")

    c = add("session-register", "把当前对话登记为 manager / planner / lead", cmd_session_register)
    c.add_argument("--role", required=True, choices=["manager", "planner", "lead"])
    c.add_argument("--id")
    c.add_argument("--step")
    c.add_argument("--group", help="lead 负责父任务时填父任务编号")
    c.add_argument("--title")

    c = add("session-update", "更新某个对话的状态或标题", cmd_session_update)
    c.add_argument("--id", required=True)
    c.add_argument("--status", choices=["active", "closed", "replaced"])
    c.add_argument("--title")

    add("session-list", "列出登记的对话", cmd_session_list)

    c = add("setup", "安装子 agent 角色文件", cmd_setup)
    c.add_argument("--plan", default="coding", help="套餐：" + "、".join(PLANS))
    c.add_argument("--scope", default="user", choices=["user", "project"])
    c.add_argument("--force", action="store_true", help="覆盖内容不同的旧文件")
    c.add_argument("--dry-run", action="store_true", help="只看会做什么")

    add("check", "自检：角色文件、版本、环境", cmd_check)
    return parser


def main(argv=None) -> int:
    global JSON_MODE
    _setup_streams()
    args = build_parser().parse_args(argv)
    if not hasattr(args, "root"):
        args.root = None
    if not hasattr(args, "actor"):
        args.actor = None
    JSON_MODE = bool(getattr(args, "json", False))
    try:
        result = args.func(args)
    except UserError as exc:
        if JSON_MODE:
            print(json.dumps({"ok": False, "error": exc.message, **exc.data}, ensure_ascii=False, indent=2))
        else:
            print("错误：" + exc.message, file=sys.stderr)
            for key in ("errors", "warnings", "problems"):
                for item in exc.data.get(key, []):
                    text = item.get("message", "") if isinstance(item, dict) else str(item)
                    code = item.get("code", "") if isinstance(item, dict) else ""
                    print(f"  [{code}] {text}", file=sys.stderr)
        return 1
    if JSON_MODE:
        print(json.dumps({"ok": True, **(result or {})}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

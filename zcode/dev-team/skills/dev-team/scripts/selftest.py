#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dev-team 自测：在临时目录里把 wf.py 的主要路径都走一遍。

三个临时项目：
- 主项目：初始化、不合规拓扑被拦、导入与自动分级、完整状态流转、并行组、计划更新、
  重任务 25% 规则、收尾停止与立即停止、恢复、体检、渲染、角色安装
- 父任务项目：Txx-xx 编号、父任务的校验与派发、牵头对话按父任务分工、整体依赖、状态推导
- 权限项目：权限说明校验、项目默认值、自定义类别、等权限、批准与拒绝、越界核对
- 模型项目：中档 worker 用 high 还是 max
- 呼叫项目：收件箱与通知、额度、读运行日志、值班监视器的判断（含真跑两个监视器）、其它修正

运行：python selftest.py
"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
WF = HERE / "wf.py"
MANAGER = "sess-manager-test"
PLANNER = "sess-planner-test"
LEAD = "sess-lead-test"
LEAD_G = "sess-lead-group-test"
LEAD_G2 = "sess-lead-group2-test"

PASS, FAIL = [], []
sys.dont_write_bytecode = True  # 把 wf.py 当模块加载时不留 __pycache__


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name if cond else f"{name} :: {detail}")
    print(("  ✓ " if cond else "  ✗ ") + name + ("" if cond else f"　[{detail}]"))


def run(args, cwd, sid=MANAGER, expect=0):
    env = dict(os.environ)
    env["ZCODE_SESSION_ID"] = sid
    env["DEV_TEAM_AGENTS_DIR"] = str(cwd / "agents-installed")
    env.pop("ZCODE_PROJECT_DIR", None)  # 隔离：不能让测试跑到别的工作区去
    r = subprocess.run(
        [sys.executable, "-I", str(WF), *args],
        cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    if expect is not None and r.returncode != expect:
        raise AssertionError(
            f"命令 {' '.join(args)} 期望退出码 {expect}，实际 {r.returncode}\n--stdout--\n{r.stdout[-1500:]}\n--stderr--\n{r.stderr[-1500:]}"
        )
    return r


def jrun(args, cwd, sid=MANAGER, expect=0):
    return json.loads(run(["--json", *args], cwd, sid, expect).stdout)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")


def new_proj(tmp: Path, name: str) -> Path:
    proj = tmp / name
    proj.mkdir()
    git(proj, "init", "-b", "main")
    git(proj, "config", "user.email", "test@example.com")
    git(proj, "config", "user.name", "selftest")
    run(["init", "--name", name, "--request", "做一个演示功能"], proj)
    return proj


def load_wf():
    """把 wf.py 当模块加载进来，直接测里面不需要起进程的函数。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("devteam_wf", WF)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["devteam_wf"] = mod
    spec.loader.exec_module(mod)
    return mod


def raw_data(proj: Path) -> dict:
    return json.loads((proj / ".workflow" / "tasks.json").read_text(encoding="utf-8"))


def write_plan(proj: Path, name: str, plan: dict) -> Path:
    p = proj / ".workflow" / "plans" / name
    p.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def plan_docs(proj: Path, version: int):
    """模拟规划对话的归档产出：计划正文、拓扑存档、通俗讲解（体检会核对）。"""
    d = proj / ".workflow" / "plans"
    for suffix, text in ((f"plan-v{version}.md", "# 计划正文\n"), (f"plan-v{version}-topology.md", "# 拓扑\n"),
                         (f"plan-v{version}-explain.md", "# 通俗讲解\n")):
        (d / suffix).write_text(text, encoding="utf-8")


def brief_and_report(proj: Path, tid: str, files=None, structure=False, impact="none", status="done", needs=None, used=None):
    d = proj / ".workflow" / "tasks"
    d.mkdir(exist_ok=True)
    (d / f"{tid}-brief.md").write_text(f"# {tid}\n\n目标：略\n\n## 验收标准\n1. 可检验\n", encoding="utf-8")
    obj = {"task": tid, "status": status, "changed_files": files or [f"src/{tid.lower()}.py"],
           "structure_changed": structure, "doc_impact": impact, "summary": "s", "evidence": "e", "open_issues": []}
    if needs is not None:
        obj["needs_permission"] = needs
    if used is not None:
        obj["permissions_used"] = used
    (d / f"{tid}-report.md").write_text("```json wf-report\n" + json.dumps(obj, ensure_ascii=False) + "\n```\n\n说明。\n", encoding="utf-8")


def review(proj: Path, tid: str, rnd: int, verdict: str, findings=None):
    d = proj / ".workflow" / "tasks"
    obj = {"task": tid, "round": rnd, "verdict": verdict, "docs_in_sync": True,
           "checks": "跑了验收", "findings": findings or [], "doubts": [], "summary": "s"}
    (d / f"{tid}-review-r{rnd}.md").write_text(
        "```json wf-review\n" + json.dumps(obj, ensure_ascii=False) + "\n```\n\n说明。\n", encoding="utf-8")


def tasks(proj: Path):
    return {t["id"]: t for t in raw_data(proj)["tasks"]}


def full_pass(proj: Path, tid: str, sid=MANAGER, structure=False, impact="none", used=None):
    """一个标准小步骤的完整生命周期：任务书→start→submit→审查→pass。"""
    brief_and_report(proj, tid, structure=structure, impact=impact, used=used)
    run(["start", tid], proj, sid=sid)
    run(["submit", tid], proj, sid=sid)
    review(proj, tid, tasks(proj)[tid]["review_round"] + 1, "pass")
    run(["pass", tid, "--docs-updated"] if (structure or impact != "none") else ["pass", tid], proj, sid=sid)


def set_status(proj: Path, tid: str, status: str):
    """白盒：直接改 tasks.json 模拟"另一个 worker 正在做"的场景。"""
    data = raw_data(proj)
    for t in data["tasks"]:
        if t["id"] == tid:
            t["status"] = status
    (proj / ".workflow" / "tasks.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def leaf(tid, step, title, tier="light", deps=None, pg=None, touches=None, **extra):
    t = {"id": tid, "title": title, "step": step, "tier": tier, "goal": f"{title}的目标",
         "acceptance": [f"{title}可用"], "touches": touches or [f"src/{tid.lower()}.py"], "depends_on": deps or []}
    if pg:
        t["parallel_group"] = pg
    t.update(extra)
    return t


def group(gid, step, title, deps=None):
    g = {"id": gid, "group": True, "title": title, "step": step, "goal": f"{title}的总目标"}
    if deps:
        g["depends_on"] = deps
    return g


PLAN_V1 = {
    "steps": [
        {"id": "S1", "title": "打地基", "goal": "基础模块"},
        {"id": "S2", "title": "并行功能", "goal": "三个能同时做的功能加两件收尾"},
    ],
    "tasks": [
        leaf("T01", "S1", "核心模块", "mid"),
        leaf("T02", "S1", "配置文件", deps=["T01"]),
        leaf("T03", "S2", "功能甲", "mid", deps=["T01"], pg="G1", touches=["src/feature_a.py"]),
        leaf("T04", "S2", "功能乙", "mid", deps=["T01"], pg="G1", touches=["src/feature_b.py"]),
        leaf("T05", "S2", "功能丙", "heavy", deps=["T01"], pg="G1", touches=["src/feature_c.py"]),
        leaf("T06", "S2", "接乙的收尾", deps=["T04"], touches=["src/feature_b2.py"]),
        leaf("T07", "S2", "接丙的收尾", deps=["T05"], touches=["src/feature_c2.py"]),
    ],
}

BAD_PLANS = [
    ("重复编号", {"steps": [{"id": "S1", "title": "a"}],
                  "tasks": [leaf("T01", "S1", "x"), leaf("T01", "S1", "y")]}, "E01"),
    ("依赖不存在", {"steps": [{"id": "S1", "title": "a"}], "tasks": [leaf("T01", "S1", "x", deps=["T99"])]}, "E03"),
    ("循环依赖", {"steps": [{"id": "S1", "title": "a"}],
                  "tasks": [leaf("T01", "S1", "x", deps=["T02"]), leaf("T02", "S1", "y", deps=["T01"])]}, "E04"),
    ("并行组里有依赖", {"steps": [{"id": "S1", "title": "a"}],
                        "tasks": [leaf("T01", "S1", "x"),
                                  leaf("T02", "S1", "y", deps=["T01"], pg="G", touches=["src/b.py"]),
                                  leaf("T03", "S1", "z", pg="G", touches=["src/c.py"])]}, "E06"),
    ("并行组超上限", {"steps": [{"id": "S1", "title": "a"}],
                      "tasks": [leaf(f"T0{i}", "S1", "x", pg="G") for i in range(1, 5)]}, "E05"),
    ("同组碰同一文件", {"steps": [{"id": "S1", "title": "a"}],
                        "tasks": [leaf("T01", "S1", "x", pg="G", touches=["src/a"]),
                                  leaf("T02", "S1", "y", pg="G", touches=["src/a/b.py"]),
                                  leaf("T03", "S1", "z", pg="G", touches=["src/other.py"])]}, "E08"),
    ("组内不同波次", {"steps": [{"id": "S1", "title": "a"}, {"id": "S2", "title": "b"}],
                      "tasks": [leaf("T01", "S1", "x"),
                                leaf("T02", "S2", "y", deps=["T01"], pg="G", touches=["src/b.py"]),
                                leaf("T03", "S2", "z", pg="G", touches=["src/c.py"])]}, "E06"),
    ("子任务没有父任务", {"steps": [{"id": "S1", "title": "a"}], "tasks": [leaf("T02-1", "S1", "x")]}, "E22"),
    ("父任务只有一个子任务", {"steps": [{"id": "S1", "title": "a"}],
                            "tasks": [group("T02", "S1", "g"), leaf("T02-1", "S1", "x")]}, "E23"),
    ("多层编号", {"steps": [{"id": "S1", "title": "a"}],
                  "tasks": [group("T02", "S1", "g"), leaf("T02-1", "S1", "x"), leaf("T02-1-1", "S1", "y")]}, "E20"),
    ("子任务依赖自己的父任务", {"steps": [{"id": "S1", "title": "a"}],
                            "tasks": [group("T02", "S1", "g"), leaf("T02-1", "S1", "x"), leaf("T02-2", "S1", "y", deps=["T02"])]}, "E25"),
    ("父任务依赖自己的子任务", {"steps": [{"id": "S1", "title": "a"}],
                            "tasks": [group("T02", "S1", "g", deps=["T02-2"]), leaf("T02-1", "S1", "x"), leaf("T02-2", "S1", "y")]}, "E25"),
    ("父任务自己带难度", {"steps": [{"id": "S1", "title": "a"}],
                        "tasks": [dict(group("T02", "S1", "g"), tier="heavy"), leaf("T02-1", "S1", "x"), leaf("T02-2", "S1", "y")]}, "E21"),
    ("并行组跨父任务和直属", {"steps": [{"id": "S1", "title": "a"}],
                            "tasks": [group("T02", "S1", "g"),
                                      leaf("T02-1", "S1", "x", pg="G", touches=["src/a.py"]),
                                      leaf("T03", "S1", "y", pg="G", touches=["src/b.py"]), leaf("T02-2", "S1", "z")]}, "E29"),
    ("子任务和大步骤不一致", {"steps": [{"id": "S1", "title": "a"}, {"id": "S2", "title": "b"}],
                            "tasks": [group("T02", "S1", "g"), leaf("T02-1", "S1", "x"), leaf("T02-2", "S2", "y")]}, "E24"),
    ("父任务的大步骤不存在", {"steps": [{"id": "S1", "title": "a"}],
                            "tasks": [group("T02", "S9", "g"), leaf("T02-1", "S9", "x"), leaf("T02-2", "S9", "y")]}, "E02"),
]


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="dev-team-selftest-"))
    print(f"临时目录：{tmp}\n")
    proj = new_proj(tmp, "主项目")

    print("== 1 初始化 ==")
    check("init 记下需求原话", "做一个演示功能" in (proj / ".workflow" / "requirements.md").read_text(encoding="utf-8"))
    for f in ("config.json", "permissions.json", "tasks.json", "sessions.json", "journal.jsonl", "README.md",
              "STATE.md", "KANBAN.md", "board.html", "board-data.js", "topology.svg"):
        check(f".workflow/{f} 存在", (proj / ".workflow" / f).exists())
    run(["init"], proj, expect=1)
    check("重复 init 被拒", True)
    run(["session-register", "--role", "manager"], proj)
    run(["decision-add", "--question", "用哪个库", "--answer", "用标准库", "--decision", "标准库", "--why", "省依赖"], proj)
    check("decisions.md 记了 D1", "## D1" in (proj / ".workflow" / "decisions.md").read_text(encoding="utf-8"))
    run(["phase-set", "executing"], proj, expect=1)
    check("没导入任务树不能进执行", True)
    pol = run(["policy"], proj).stdout
    check("权限策略：默认不联网；装依赖 manager 可批；写工作区外要问用户",
          "不联网" in pol and "联网装依赖" in pol and "写工作区外" in pol.split("必须问用户的")[1], pol[-300:])

    print("== 2 不合规拓扑全被拦 ==")
    for i, (name, plan, code) in enumerate(BAD_PLANS):
        write_plan(proj, f"bad-{i}-plan-v1-tasks.json", plan)
        r = run(["import", f".workflow/plans/bad-{i}-plan-v1-tasks.json"], proj, expect=1)
        check(f"拦截：{name}", code in r.stderr and "什么都没有写入" in r.stderr, r.stderr[-160:])
    check("tasks.json 仍是空任务树", raw_data(proj)["tasks"] == [])
    outside = tmp / "outside.json"
    outside.write_text(json.dumps(PLAN_V1, ensure_ascii=False), encoding="utf-8")
    run(["import", "--apply", str(outside)], proj, expect=1)
    check("apply 时文件必须在 plans/ 下", True)

    print("== 3 合法拓扑：校验、自动分级、导入 ==")
    write_plan(proj, "plan-v1-tasks.json", PLAN_V1)
    j = jrun(["import", ".workflow/plans/plan-v1-tasks.json"], proj)
    check("校验通过且未写入", j["applied"] is False)
    disp = {d["id"]: d["dispatch"] for d in j["dispatch"]}
    check("S1 自动直管（2 个直属小步骤、无并行）", disp["S1"] == "direct")
    check("S2 自动交给牵头对话（5 个直属小步骤 > 4）", disp["S2"] == "lead", str(disp))
    check("校验模式显示了派发方式", "牵头对话" in run(["import", ".workflow/plans/plan-v1-tasks.json"], proj).stdout)
    check("重任务 1/7 不触发严格审核", j["heavy"] == ["T05"] and not any(w["code"] == "W02" for w in j["warnings"]), str(j["warnings"]))
    run(["import", "--apply", ".workflow/plans/plan-v1-tasks.json"], proj)
    plan_docs(proj, 1)
    t = tasks(proj)
    check("7 个小步骤入库", len([x for x in t.values() if x.get("kind", "leaf") == "leaf"]) == 7)
    run(["start", "T01"], proj, expect=1)
    check("规划中阶段不能派发", "执行中" in run(["start", "T01"], proj, expect=1).stderr)
    run(["phase-set", "executing"], proj)
    check("总调度切到执行阶段", raw_data(proj)["phase"] == "executing")
    check("T05 波次=2（T01→T05）", t["T05"]["layer"] == 1, str(t["T05"]["layer"]))
    check("T07 波次=3（T01→T05→T07）", t["T07"]["layer"] == 2, str(t["T07"]["layer"]))
    nxt = jrun(["next"], proj)
    check("下一批是 T01（直管优先）", nxt["kind"] == "task" and nxt["batch"][0]["id"] == "T01", nxt["message"])

    print("== 4 派发权检查 ==")
    run(["session-register", "--role", "planner"], proj, sid=PLANNER)
    check("规划师登记成功", True)
    out = run(["perms", "T01"], proj).stdout
    check("写任务书前就能拿到这个任务的许可和验收标准", "验收标准" in out and "权限" in out and "只做工作区内的常规开发操作" in out, out[-300:])
    run(["start", "T01"], proj, sid="sess-nobody", expect=1)
    check("未登记的对话不能 start", "session-register" in run(["start", "T01"], proj, sid="sess-nobody", expect=1).stderr)
    run(["start", "T03"], proj, expect=1)
    check("manager 不能 start 交给牵头对话的大步骤的任务", "牵头对话" in run(["start", "T03"], proj, expect=1).stderr)
    run(["start", "T01"], proj, expect=1)
    check("没有任务书不能 start", "任务书" in run(["start", "T01"], proj, expect=1).stderr)

    print("== 5 直管步骤的完整流转（含存档提交） ==")
    brief_and_report(proj, "T01", files=["src/core.py"])
    out = run(["start", "T01"], proj).stdout
    check("start 输出权限一节（默认只做工作区内操作）", "权限" in out and "只做工作区内的常规开发操作" in out, out[-300:])
    (proj / "src").mkdir(exist_ok=True)
    (proj / "src" / "core.py").write_text("x = 1\n", encoding="utf-8")
    run(["submit", "T01"], proj)
    review(proj, "T01", 1, "pass")
    j = jrun(["pass", "T01"], proj)
    check("T01 已完成", tasks(proj)["T01"]["status"] == "done")
    check("存档点已提交", j["commit"]["committed"], str(j["commit"])[:160])
    stat = git(proj, "show", "--stat", "--format=", "HEAD").stdout
    check("提交包含交付的文件", "src/core.py" in stat, stat[:160])

    print("== 6 打回三次转阻塞、用户裁决 ==")
    brief_and_report(proj, "T02", files=["src/config.json"])
    run(["start", "T02"], proj)
    (proj / "src" / "config.json").write_text("{}", encoding="utf-8")
    run(["submit", "T02"], proj)
    review(proj, "T02", 1, "reject", findings=[{"problem": "缺字段", "file": "src/config.json", "line": 1, "severity": "high", "evidence": "e"}])
    check("第 1 次打回 → 打回修改", jrun(["reject", "T02"], proj)["status"] == "rework")
    run(["submit", "T02"], proj, expect=1)
    check("打回状态不能直接送审", True)
    run(["start", "T02"], proj)
    run(["submit", "T02"], proj)
    review(proj, "T02", 2, "reject", findings=[{"problem": "还是缺", "file": "src/config.json", "line": 1, "severity": "high", "evidence": "e"}])
    check("第 2 次打回仍 → 打回修改", jrun(["reject", "T02"], proj)["status"] == "rework")
    run(["start", "T02"], proj)
    run(["submit", "T02"], proj)
    review(proj, "T02", 3, "reject", findings=[{"problem": "第三次", "file": "src/config.json", "line": 1, "severity": "high", "evidence": "e"}])
    check("第 3 次打回 → 阻塞等裁决", jrun(["reject", "T02"], proj)["status"] == "blocked")
    check("下一批提示阻塞", jrun(["next"], proj)["kind"] == "blocked")
    j = jrun(["decide", "T02", "--action", "skip", "--note", "这个先不要了"], proj)
    check("裁决 skip 生效", j["status"] == "skipped")
    check("现状卡记录了裁决", "裁决" in (proj / ".workflow" / "STATE.md").read_text(encoding="utf-8"))
    nxt = jrun(["next"], proj)
    check("裁决后提示开 S2 牵头对话",
          nxt["kind"] == "open-lead" and nxt["unit"]["kind"] == "step" and nxt["unit"]["id"] == "S2", nxt["message"])

    print("== 7 并行组：整组派发、并行时只提交本任务文件 ==")
    j = jrun(["next", "--step", "S2"], proj, sid=LEAD)
    check("牵头视角：整组三个待发", j["kind"] == "group" and [b["id"] for b in j["batch"]] == ["T03", "T04", "T05"], j["message"])
    run(["session-register", "--role", "lead", "--step", "S2"], proj, sid=LEAD)
    for tid in ("T03", "T04", "T05"):
        brief_and_report(proj, tid)
    run(["start", "T03"], proj, sid=LEAD)
    j = jrun(["next", "--step", "S2"], proj, sid=LEAD)
    check("T03 进行中后补发同组其余", j["kind"] == "group" and [b["id"] for b in j["batch"]] == ["T04", "T05"], j["message"])
    run(["start", "T04"], proj, sid=LEAD)
    run(["start", "T05"], proj, sid=LEAD)
    check("并行 3 个 = 上限，正常", True)
    (proj / "src" / "t03.py").write_text("a\n", encoding="utf-8")
    (proj / "src" / "t04.py").write_text("b\n", encoding="utf-8")
    run(["submit", "T03"], proj, sid=LEAD)
    review(proj, "T03", 1, "pass")
    j = jrun(["pass", "T03"], proj, sid=LEAD)
    check("并行时通过 → 提交范围受限", j["commit"]["committed"] and "只提交本任务的文件" in j["commit"]["scope"], str(j["commit"])[:160])
    stat = git(proj, "show", "--stat", "--format=", "HEAD").stdout
    check("只含 T03 的文件", "t03.py" in stat and "t04.py" not in stat, stat[:160])
    run(["submit", "T04"], proj, sid=LEAD)
    review(proj, "T04", 1, "pass")
    run(["pass", "T04"], proj, sid=LEAD)

    print("== 8 结构变更必须先更新 ARCHITECTURE.md ==")
    brief_and_report(proj, "T05", files=["src/feature_c.py"], structure=True, impact="architecture")
    run(["start", "T05"], proj, sid=LEAD)
    (proj / "src" / "feature_c.py").write_text("c\n", encoding="utf-8")
    run(["submit", "T05"], proj, sid=LEAD)
    review(proj, "T05", 1, "pass")
    r = run(["pass", "T05"], proj, sid=LEAD, expect=1)
    check("结构变了没更新文档 → pass 被拒", "--docs-updated" in r.stderr, r.stderr[-200:])
    arch = proj / ".workflow" / "ARCHITECTURE.md"
    arch.write_text(arch.read_text(encoding="utf-8") + "\n- 功能丙模块（新）\n", encoding="utf-8")
    run(["pass", "T05", "--docs-updated"], proj, sid=LEAD)
    check("更新文档后 pass 通过", tasks(proj)["T05"]["status"] == "done")
    nxt = jrun(["next", "--step", "S2"], proj, sid=LEAD)
    check("接着派 T06", nxt["kind"] == "task" and nxt["batch"][0]["id"] == "T06", nxt["message"])
    full_pass(proj, "T06", sid=LEAD)
    full_pass(proj, "T07", sid=LEAD)
    check("全部完成 → 提示收尾", jrun(["next"], proj)["kind"] == "done")
    run(["phase-set", "executing"], proj, expect=1)
    check("已在执行中不能重复进入", True)

    print("== 9 计划 v2：保留、重排、待复核 ==")
    v2 = copy.deepcopy(PLAN_V1)
    v2["tasks"][1]["goal"] = "写配置（改用分层格式）"      # T02 内容变（原已跳过 → 重排）
    v2["tasks"][4]["touches"] = ["src/feature_c.py", "src/feature_c2x.py"]  # T05 内容变 → T07 待复核
    write_plan(proj, "plan-v2-tasks.json", v2)
    j = jrun(["import", "--apply", ".workflow/plans/plan-v2-tasks.json", "--version", "2"], proj)
    plan_docs(proj, 2)
    t = tasks(proj)
    check("T01 未变保持 done", t["T01"]["status"] == "done")
    check("T02 内容变了 → 重新排队", t["T02"]["status"] == "todo", t["T02"]["status"])
    check("T05 内容变了 → 重新排队", t["T05"]["status"] == "todo", t["T05"]["status"])
    check("T07 上游重做 → 待复核", t["T07"]["status"] == "recheck", t["T07"]["status"])
    check("T06 不受影响保持 done", t["T06"]["status"] == "done")
    j = jrun(["next"], proj)
    check("总调度看到牵头对话在处理复核", j["kind"] == "lead-working" and "T07" in j["message"], j["message"])
    j = jrun(["next", "--step", "S2"], proj, sid=LEAD)
    check("牵头对话这边下一批是复核 T07", j["kind"] == "recheck" and j["batch"][0]["id"] == "T07", j["message"])
    review(proj, "T07", t["T07"]["review_round"] + 1, "pass")
    run(["pass", "T07"], proj, sid=LEAD)
    check("复核通过 → 已完成", tasks(proj)["T07"]["status"] == "done")
    full_pass(proj, "T02", sid=MANAGER)  # 直管步骤由 manager 走流程
    full_pass(proj, "T05", sid=LEAD)

    print("== 10 重任务：占比不超 25% 不严格审核，超过才严格 ==")
    ok_plan = {"steps": [{"id": "S9", "title": "a"}],
               "tasks": [leaf("T01", "S9", "x", "heavy"), leaf("T02", "S9", "y"), leaf("T03", "S9", "z"), leaf("T04", "S9", "w"), leaf("T05", "S9", "v")]}
    write_plan(proj, "ratio-ok-plan-v1-tasks.json", ok_plan)
    j = jrun(["import", ".workflow/plans/ratio-ok-plan-v1-tasks.json"], proj)
    check("重任务 20%：没写理由也通过，不提醒", not any(x["code"] in ("W02", "E28") for x in j["warnings"]), str(j["warnings"]))
    strict = {"steps": [{"id": "S9", "title": "a"}],
              "tasks": [leaf("T01", "S9", "x", "heavy"), leaf("T02", "S9", "y", "heavy"), leaf("T03", "S9", "z", "heavy"),
                        leaf("T04", "S9", "w"), leaf("T05", "S9", "v"), leaf("T06", "S9", "u")]}
    write_plan(proj, "ratio-strict-plan-v1-tasks.json", strict)
    r = run(["import", ".workflow/plans/ratio-strict-plan-v1-tasks.json"], proj, expect=1)
    check("重任务 50% 且没写理由 → 拒收（E28）", "E28" in r.stderr and "W02" in r.stderr, r.stderr[-200:])
    for x in strict["tasks"]:
        if x["tier"] == "heavy":
            x["why_heavy"] = "改的是一个算法内部，拆开无法单独验证"
    write_plan(proj, "ratio-strict-plan-v1-tasks.json", strict)
    r = run(["import", ".workflow/plans/ratio-strict-plan-v1-tasks.json"], proj)
    check("补上理由 → 通过，并提醒进入严格审核", "W02" in r.stdout and "严格审核" in r.stdout, r.stdout[-200:])
    cfgp = proj / ".workflow" / "config.json"
    cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    cfg["heavy_ratio_strict"] = 0.6
    cfgp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    r = run(["import", ".workflow/plans/ratio-strict-plan-v1-tasks.json"], proj)
    check("把线调到 60% → 不再提醒", "W02" not in r.stdout, r.stdout[-200:])
    cfg["heavy_ratio_strict"] = 0.25
    cfgp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    print("== 11 收尾停止 ==")
    v3 = copy.deepcopy(v2)
    v3["steps"].append({"id": "S3", "title": "追加", "goal": "停止测试用"})
    v3["tasks"] += [leaf("T08", "S3", "数据迁移", "heavy", interrupt="critical", why_critical="迁移脚本跑到一半库会坏"),
                    leaf("T09", "S3", "报表"), leaf("T10", "S3", "日志"),
                    leaf("T11", "S3", "重命名", "mid", interrupt="critical", why_critical="跨很多文件的重命名")]
    write_plan(proj, "plan-v3-tasks.json", v3)
    j = jrun(["import", "--apply", ".workflow/plans/plan-v3-tasks.json", "--version", "3"], proj)
    plan_docs(proj, 3)
    check("v3 新增 4 个任务", sorted(j["added"]) == ["T08", "T09", "T10", "T11"], str(j.get("added")))
    brief_and_report(proj, "T09")
    run(["start", "T09"], proj)
    run(["stop"], proj, expect=1)
    check("停止必须记下用户原话", True)
    run(["stop", "--note", "x"], proj, sid="sess-nobody", expect=1)
    check("没登记的对话不能发起停止", True)
    run(["interrupt", "T10"], proj, expect=1)
    check("没在做的任务不能 interrupt", True)
    j = jrun(["stop", "--mode", "graceful", "--note", "停下来"], proj)
    check("收尾停止 → 停止中", j["phase"] == "stopping" and j["stop"]["reason"] == "停下来")
    run(["stop", "--mode", "graceful", "--note", "又停"], proj, expect=1)
    check("重复发起停止被拒", True)
    nxt = jrun(["next"], proj)
    check("停止中 next 给出收尾指示", nxt["kind"] == "stop" and "T09" in nxt["message"] and "收尾" in nxt["message"], nxt["message"])
    run(["start", "T10"], proj, expect=1)
    check("停止中不能派发新任务", True)
    run(["stop", "--finish"], proj, expect=1)
    check("还有任务在跑时不能结束停止流程", True)
    run(["phase-set", "stopping"], proj, expect=1)
    check("不能直接把阶段设成停止中", True)
    brief_and_report(proj, "T09", status="partial")
    r = run(["submit", "T09"], proj, expect=1)
    check("没收尾完（partial）不能送审", "partial" in r.stderr, r.stderr[-200:])
    j = jrun(["interrupt", "T09", "--note", "收尾停止时未完成，进度见报告"], proj)
    check("没收尾完的记为被中断", j["status"] == "interrupted")
    run(["interrupt", "T09"], proj, expect=1)
    check("已经中断的不能重复 interrupt", True)
    nxt = jrun(["next"], proj)
    check("全部安静 → 提示结束停止流程", nxt["kind"] == "stop-finish", nxt["message"])
    j = jrun(["stop", "--finish"], proj)
    check("结束停止流程 → 暂停，汇报里有被中断的任务",
          j["phase"] == "paused" and "停下来" in j["summary"] and "T09" in j["summary"], j["summary"][:200])
    run(["start", "T10"], proj, expect=1)
    check("暂停时不能派发", True)
    j = jrun(["resume"], proj)
    check("恢复简报说明了暂停状态和先做的事", "phase-set resume" in j["report"])
    run(["phase-set", "resume"], proj)
    check("resume 回到执行中", raw_data(proj)["phase"] == "executing")
    nxt = jrun(["next"], proj)
    check("恢复后优先派出被中断的 T09，并提示",
          nxt["kind"] == "task" and nxt["batch"][0]["id"] == "T09" and "被中断" in nxt["message"], nxt["message"])
    out = run(["start", "T09", "--agent", "agent_abc"], proj).stdout
    check("start 记下 worker 编号并提示续做", tasks(proj)["T09"]["agent"] == "agent_abc" and "agent_abc" in out, out[-300:])
    check("有任务在做时 next 让总调度等待", jrun(["next"], proj)["kind"] == "wait")

    print("== 12 立即停止与全部停止 ==")
    brief_and_report(proj, "T11")
    set_status(proj, "T11", "doing")  # 白盒：模拟另一个 worker 正在做难收拾的任务
    j = jrun(["stop", "--mode", "now", "--note", "立即停止"], proj)
    check("立即停止 → 停止中", j["phase"] == "stopping" and j["stop"]["mode"] == "now")
    nxt = jrun(["next"], proj)
    check("普通任务进「立即停掉」名单", nxt["kind"] == "stop" and nxt["to_stop"] == ["T09"], str(nxt.get("to_stop")))
    check("难收拾的任务进「放行到完成」名单", nxt["to_finish"] == ["T11"], str(nxt.get("to_finish")))
    out = run(["interrupt", "T09", "--note", "立即停止时被中断"], proj).stdout
    check("T09 被记为中断，并说明改动未提交", tasks(proj)["T09"]["status"] == "interrupted" and "没有提交" in out, out[-200:])
    run(["submit", "T11"], proj)
    review(proj, "T11", 1, "pass")
    run(["pass", "T11"], proj)
    check("难收拾的任务放行到完成", tasks(proj)["T11"]["status"] == "done")
    j = jrun(["stop", "--finish"], proj)
    check("停止汇报列出被中断的任务", "T09" in j["summary"] and "立即停止" in j["summary"], j["summary"][:200])
    j = jrun(["resume"], proj)
    check("恢复简报优先列出被中断的任务并给出续做办法", "被中断" in j["report"] and "agent_abc" in j["report"], j["report"][:300])
    run(["phase-set", "resume"], proj)
    run(["start", "T09"], proj)
    j = jrun(["stop", "--all", "--note", "全部停止"], proj)
    check("全部停止 = 立即停止且没有例外", j["stop"]["mode"] == "now" and j["stop"]["all"] is True)
    nxt = jrun(["next"], proj)
    check("全部停止时没有放行名单", nxt["to_stop"] == ["T09"] and nxt["to_finish"] == [], str(nxt.get("to_stop")))
    run(["interrupt", "T09"], proj)
    check("全部停止后转暂停", jrun(["stop", "--finish"], proj)["phase"] == "paused")
    run(["phase-set", "resume"], proj)
    brief_and_report(proj, "T09")
    run(["start", "T09"], proj)
    run(["submit", "T09"], proj)
    review(proj, "T09", 1, "pass")
    run(["pass", "T09"], proj)
    full_pass(proj, "T08")
    full_pass(proj, "T10")
    check("追加任务全部完成 → 提示收尾", jrun(["next"], proj)["kind"] == "done")
    check("恢复后停止记录被清掉", raw_data(proj)["stop"] is None)

    print("== 13 恢复简报与体检 ==")
    set_status(proj, "T06", "doing")  # 白盒模拟：中断时做了一半、报告没写出来
    rep06 = proj / ".workflow" / "tasks" / "T06-report.md"
    backup_rep = rep06.read_text(encoding="utf-8")
    rep06.unlink()
    j = jrun(["resume"], proj)
    check("做了一半的给出重派建议", "重新派发" in j["report"], j["report"][:300])
    rep06.write_text(backup_rep, encoding="utf-8")
    j = jrun(["resume"], proj)
    check("报告写完但没送审的给出送审建议", "submit" in j["report"], j["report"][:300])
    set_status(proj, "T06", "done")
    run(["unblock", "T02"], proj, expect=1)
    check("非阻塞任务不能 unblock", True)
    d = jrun(["doctor"], proj)
    check("体检通过", d["ok"] is True, str([p["message"] for p in d["problems"]])[:400])
    rr = proj / ".workflow" / "tasks" / "T01-review-r1.md"
    backup = rr.read_text(encoding="utf-8")
    rr.unlink()
    r = run(["doctor"], proj, expect=1)
    check("缺审查报告被体检抓到", "T01" in r.stderr and "review" in r.stderr, r.stderr[-160:])
    rr.write_text(backup, encoding="utf-8")
    run(["doctor"], proj)
    check("修复后体检恢复通过", True)

    print("== 14 渲染产物 ==")
    run(["board"], proj)
    check("board-data.js 是合法 JS 数据", (proj / ".workflow" / "board-data.js").read_text(encoding="utf-8").startswith("window.WF_DATA = {"))
    svg = (proj / ".workflow" / "topology.svg").read_text(encoding="utf-8")
    check("拓扑 SVG 生成且带波次", "<svg" in svg and "第 1 波" in svg)
    md = (proj / ".workflow" / "KANBAN.md").read_text(encoding="utf-8")
    check("文字看板有派发方式标注", "牵头对话" in md and "总调度直管" in md)
    st = (proj / ".workflow" / "STATE.md").read_text(encoding="utf-8")
    check("现状卡有对话登记表", "sess-manager-test" in st)
    check("status 返回现状卡", "现状卡" in jrun(["status"], proj)["state"])

    print("== 15 角色安装 setup / check ==")
    j = jrun(["setup", "--plan", "start", "--dry-run"], proj)
    check("预演不写文件", all(f["action"].startswith("would-") for f in j["files"]))
    j = jrun(["setup", "--plan", "start"], proj)
    check("6 个角色全部安装", len(j["files"]) == 6 and all(f["action"] in ("install", "replace", "same") for f in j["files"]))
    check("安装清单里有中档深度思考版", any(f["file"] == "dev-team-worker-mid-max.md" for f in j["files"]), str([f["file"] for f in j["files"]]))
    installed = proj / "agents-installed" / "dev-team-auditor.md"
    text = installed.read_text(encoding="utf-8")
    check("start 套餐没有 GLM-5.3：审查员用它最强的一档顶替", "account:bigmodel-start-plan/glm-5.4" in text)
    check("无占位符残留", "__PROVIDER__" not in text and "__MODEL_STRONG__" not in text and "__MODEL_STANDARD__" not in text and "__MODEL_FLASH__" not in text)
    plugin_version = json.loads((HERE.parent.parent.parent / ".zcode-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    check("角色文件带版本标记，版本和插件清单一致", f"dev-team-role v{plugin_version}" in text, text[-120:])
    j = jrun(["check"], proj)
    check("自检通过", j["ok"] is True and len(j["roles"]) == 6, str(j["problems"])[:200])
    j = jrun(["setup", "--plan", "coding"], proj)
    check("重复安装：内容不同的旧文件不覆盖", any(f["action"] == "skipped" for f in j["files"]))
    j = jrun(["setup", "--plan", "coding", "--force"], proj)
    check("加 --force 后覆盖并换成 coding 套餐", all(f["action"] in ("install", "replace") for f in j["files"]))

    def header(name, key):
        m = re.search(rf"^{key}:\s*(.+)$", (proj / "agents-installed" / f"dev-team-{name}.md").read_text(encoding="utf-8"), re.M)
        return m.group(1).strip() if m else ""

    P = "account:bigmodel-individual-coding-plan/"
    want = {
        "auditor": (P + "GLM-5.3", "high"),
        "debugger": (P + "GLM-5.3", "high"),
        "worker-heavy": (P + "GLM-5.3", "high"),
        "worker-mid": (P + "GLM-5.3-Flash", "high"),
        "worker-mid-max": (P + "GLM-5.3-Flash", "max"),
        "worker-light": (P + "GLM-5.3-Flash", "low"),
    }
    for name, (model, level) in want.items():
        got = (header(name, "model"), header(name, "thoughtLevel"))
        check(f"{name}：{model.split('/')[1]} / {level}", got == (model, level), str(got))

    # ---------------- 父任务项目 ----------------
    print("\n== 16 父任务：校验、派发、牵头对话分工 ==")
    gproj = new_proj(tmp, "父任务项目")
    run(["session-register", "--role", "manager"], gproj)
    GROUP_PLAN = {
        "steps": [{"id": "S1", "title": "地基"}, {"id": "S2", "title": "功能"}, {"id": "S3", "title": "收尾"}],
        "tasks": [
            leaf("T01", "S1", "核心", "mid"),
            group("T02", "S2", "数据导入", deps=["T01"]),
            leaf("T02-1", "S2", "解析文件", "mid"),
            leaf("T02-2", "S2", "校验数据", deps=["T02-1"], pg="P1", touches=["src/validate.py"]),
            leaf("T02-3", "S2", "写入数据库", "mid", deps=["T02-1"], pg="P1", touches=["src/db.py"]),
            group("T03", "S2", "导出", deps=["T02"]),
            leaf("T03-1", "S2", "生成报表"),
            leaf("T03-2", "S2", "写文件", "mid", deps=["T03-1"]),
            leaf("T04", "S3", "文档", deps=["T02", "T03"]),
        ],
    }
    write_plan(gproj, "plan-v1-tasks.json", GROUP_PLAN)
    j = jrun(["import", ".workflow/plans/plan-v1-tasks.json"], gproj)
    check("含父任务的大步骤：直属部分归总调度", {d["id"]: d["dispatch"] for d in j["dispatch"]}["S2"] == "direct", str(j["dispatch"])[:300])
    check("校验结果列出父任务和子任务数", any(g["id"] == "T02" and g["children"] == 3 for g in j["groups"]), str(j["groups"]))
    run(["import", "--apply", ".workflow/plans/plan-v1-tasks.json"], gproj)
    plan_docs(gproj, 1)
    run(["phase-set", "executing"], gproj)
    t = tasks(gproj)
    check("父任务和 6 个叶子一起入库", t["T02"]["kind"] == "group" and t["T02"]["children"] == ["T02-1", "T02-2", "T02-3"])
    check("子任务的 step 从父任务继承", t["T02-1"]["step"] == "S2")
    check("父任务的依赖传给每个子任务", t["T02-1"]["deps_expanded"] == ["T01"], str(t["T02-1"]["deps_expanded"]))
    check("整体依赖展开成全部子任务", set(t["T03-1"]["deps_expanded"]) == {"T02-1", "T02-2", "T02-3"}, str(t["T03-1"]["deps_expanded"]))
    check("T04 的波次在最后", t["T04"]["layer"] == 5, str(t["T04"]["layer"]))
    r = run(["start", "T02"], gproj, expect=1)
    check("父任务不能直接派发", "父任务" in r.stderr, r.stderr[-200:])
    r = run(["start", "T02-1"], gproj, expect=1)
    check("manager 也不能直接派子任务", "牵头对话" in r.stderr, r.stderr[-200:])
    run(["session-register", "--role", "lead", "--step", "S2"], gproj, sid=LEAD)
    r = run(["start", "T02-1"], gproj, sid=LEAD, expect=1)
    check("只负责大步骤的牵头对话不能派父任务的子任务", "牵头对话" in r.stderr, r.stderr[-200:])
    full_pass(gproj, "T01")
    nxt = jrun(["next"], gproj)
    check("T01 完成后提示为父任务 T02 开牵头对话",
          nxt["kind"] == "open-lead" and nxt["unit"]["kind"] == "group" and nxt["unit"]["id"] == "T02", nxt["message"])
    j = jrun(["session-register", "--role", "lead", "--group", "T02"], gproj, sid=LEAD_G)
    check("牵头对话按父任务登记（大步骤自动推断）", j["step"] == "S2" and j["group"] == "T02")
    nxt = jrun(["next", "--group", "T02"], gproj, sid=LEAD_G)
    check("牵头对话只看到父任务范围内的任务", nxt["kind"] == "task" and nxt["batch"][0]["id"] == "T02-1", nxt["message"])
    brief_and_report(gproj, "T02-3")
    r = run(["start", "T02-3"], gproj, sid=LEAD_G, expect=1)
    check("子任务前置没完成不能 start", "前置" in r.stderr, r.stderr[-200:])
    r = run(["start", "T01"], gproj, sid=LEAD_G, expect=1)
    check("父任务的牵头对话不能动范围外的任务", "总调度直管" in r.stderr, r.stderr[-200:])
    full_pass(gproj, "T02-1", sid=LEAD_G)
    nxt = jrun(["next", "--group", "T02"], gproj, sid=LEAD_G)
    check("父任务内的并行组整组派发", nxt["kind"] == "group" and [b["id"] for b in nxt["batch"]] == ["T02-2", "T02-3"], nxt["message"])
    for tid in ("T02-2", "T02-3"):
        brief_and_report(gproj, tid)
        run(["start", tid], gproj, sid=LEAD_G)
    run(["submit", "T02-2"], gproj, sid=LEAD_G)
    review(gproj, "T02-2", 1, "pass")
    j = jrun(["pass", "T02-2"], gproj, sid=LEAD_G)
    check("子任务没全完成时父任务是进行中", tasks(gproj)["T02"]["status"] == "doing" and j["groups_done"] == [])
    run(["submit", "T02-3"], gproj, sid=LEAD_G)
    review(gproj, "T02-3", 1, "pass")
    j = jrun(["pass", "T02-3"], gproj, sid=LEAD_G)
    check("最后一个子任务通过 → 父任务自动完成", tasks(gproj)["T02"]["status"] == "done" and j["groups_done"] == ["T02"])
    check("提交说明写了父任务完成", "父任务 T02" in git(gproj, "log", "-1", "--format=%B").stdout)
    check("父任务范围的 next：已全部完成", jrun(["next", "--group", "T02"], gproj, sid=LEAD_G)["kind"] == "done")
    nxt = jrun(["next"], gproj)
    check("接着提示为 T03 开牵头对话", nxt["kind"] == "open-lead" and nxt["unit"]["id"] == "T03", nxt["message"])
    run(["session-register", "--role", "lead", "--group", "T03"], gproj, sid=LEAD_G2)
    full_pass(gproj, "T03-1", sid=LEAD_G2)
    full_pass(gproj, "T03-2", sid=LEAD_G2)
    nxt = jrun(["next"], gproj)
    check("两个父任务都完成后，整体依赖它们的 T04 就绪", nxt["kind"] == "task" and nxt["batch"][0]["id"] == "T04", nxt["message"])
    full_pass(gproj, "T04")
    check("全部完成", jrun(["next"], gproj)["kind"] == "done")
    md = (gproj / ".workflow" / "KANBAN.md").read_text(encoding="utf-8")
    check("文字看板把父任务单独列出", "父任务｜牵头对话" in md and "T02-1" in md)
    st = (gproj / ".workflow" / "STATE.md").read_text(encoding="utf-8")
    check("现状卡有父任务表", "父任务（各自由一个牵头对话负责）" in st)
    svg = (gproj / ".workflow" / "topology.svg").read_text(encoding="utf-8")
    check("拓扑图里有父任务汇总块", 'class="junc"' in svg and ">T02<" in svg)
    data = (gproj / ".workflow" / "board-data.js").read_text(encoding="utf-8")
    check("看板数据带父任务和子任务关系", '"parent": "T02"' in data and '"groups": [' in data)
    d = jrun(["doctor"], gproj)
    check("父任务项目体检通过", d["ok"] is True, str([p["message"] for p in d["problems"]])[:300])

    print("== 17 父任务：计划更新后的重排与复核 ==")
    g2 = copy.deepcopy(GROUP_PLAN)
    g2["tasks"][2]["goal"] = "解析文件（改用流式）"  # T02-1 内容变
    write_plan(gproj, "plan-v2-tasks.json", g2)
    j = jrun(["import", "--apply", ".workflow/plans/plan-v2-tasks.json", "--version", "2"], gproj)
    plan_docs(gproj, 2)
    t = tasks(gproj)
    check("T02-1 内容变了 → 重新排队", t["T02-1"]["status"] == "todo", t["T02-1"]["status"])
    check("依赖它的下游（含跨父任务）转待复核", set(j["rechecked"]) == {"T02-2", "T02-3", "T03-1", "T03-2", "T04"}, str(j["rechecked"]))
    check("父任务状态跟着变回进行中", t["T02"]["status"] == "doing")
    rep = jrun(["resume"], gproj)["report"]
    check("恢复简报列出没完成的父任务", "没完成的父任务" in rep and "T02" in rep)
    nxt = jrun(["next", "--group", "T02"], gproj, sid=LEAD_G)
    check("牵头对话先做待复核的", nxt["kind"] == "recheck" and nxt["batch"][0]["id"] == "T02-2", nxt["message"])

    # ---------------- 权限项目 ----------------
    print("\n== 18 权限：说明校验、默认值、自定义类别 ==")
    pproj = new_proj(tmp, "权限项目")
    run(["session-register", "--role", "manager"], pproj)
    run(["stop", "--note", "先停一下"], pproj)
    check("规划阶段停止：直接暂停", raw_data(pproj)["phase"] == "paused")
    run(["phase-set", "resume"], pproj)
    check("resume 回到规划中", raw_data(pproj)["phase"] == "planning")
    PERM_PLAN = {
        "steps": [{"id": "S1", "title": "a"}],
        "tasks": [
            leaf("T01", "S1", "装依赖", permissions={"network": "install", "outside_read": ["D:/sdk"], "rules": ["只能用 conda"], "notes": "要装 requests"}),
            leaf("T02", "S1", "用真机", permissions={"custom": {"device": True}}),
            leaf("T03", "S1", "普通"),
        ],
    }
    write_plan(pproj, "plan-v1-tasks.json", PERM_PLAN)
    r = run(["import", ".workflow/plans/plan-v1-tasks.json"], pproj, expect=1)
    check("没登记的自定义类别被拒（E33）", "E33" in r.stderr, r.stderr[-200:])
    pp = pproj / ".workflow" / "permissions.json"
    pol = json.loads(pp.read_text(encoding="utf-8"))
    pol["custom_categories"] = {"device": {"label": "连接真机或模拟器", "approver": "user"}}
    pp.write_text(json.dumps(pol, ensure_ascii=False, indent=2), encoding="utf-8")
    badp = copy.deepcopy(PERM_PLAN)
    badp["tasks"][0]["permissions"] = {"foo": "bar"}
    write_plan(pproj, "bad-perm-plan-v1-tasks.json", badp)
    check("不认识的类别被拒（E30）", "E30" in run(["import", ".workflow/plans/bad-perm-plan-v1-tasks.json"], pproj, expect=1).stderr)
    badp["tasks"][0]["permissions"] = {"network": "sometimes"}
    write_plan(pproj, "bad-perm-plan-v1-tasks.json", badp)
    check("联网取值不合法被拒（E31）", "E31" in run(["import", ".workflow/plans/bad-perm-plan-v1-tasks.json"], pproj, expect=1).stderr)
    badp["tasks"][0]["permissions"] = {"local_heavy": ["rm-everything"]}
    write_plan(pproj, "bad-perm-plan-v1-tasks.json", badp)
    check("本机高影响操作取值不合法被拒（E32）", "E32" in run(["import", ".workflow/plans/bad-perm-plan-v1-tasks.json"], pproj, expect=1).stderr)
    run(["import", "--apply", ".workflow/plans/plan-v1-tasks.json"], pproj)
    plan_docs(pproj, 1)
    run(["phase-set", "executing"], pproj)
    brief_and_report(pproj, "T01")
    out = run(["start", "T01"], pproj).stdout
    check("start 输出任务自己的权限说明", "联网：只装依赖" in out and "D:/sdk" in out and "只能用 conda" in out, out[-400:])
    check("start 输出权限的兜底规矩", "以上之外的一律不做" in out)

    print("== 19 权限：申请、批准、越界核对 ==")
    brief_and_report(pproj, "T01", status="need_permission",
                     needs=[{"category": "network", "value": "full", "what": "访问文档站查接口", "why": "接口文档只在网上"},
                            {"category": "outside_write", "value": "C:/Windows/x", "what": "改系统配置", "why": "要注册服务"}])
    j = jrun(["hold", "T01"], pproj)
    check("worker 申请 → 等权限", j["status"] == "need_perm")
    check("联网属于 manager 可批，写工作区外必须问用户", [x["approver"] for x in j["request"]] == ["manager", "user"], str(j["request"]))
    nxt = jrun(["next"], pproj)
    check("下一批提示等权限", nxt["kind"] == "need-perm" and nxt["batch"][0]["id"] == "T01", nxt["message"])
    brief_and_report(pproj, "T02", used=[{"category": "custom:device", "what": "连了真机"}])
    out = run(["start", "T02"], pproj).stdout
    check("等权限的任务不占执行位，别的任务照常派", tasks(pproj)["T02"]["status"] == "doing")
    check("start 输出里的自定义类别", "连接真机或模拟器" in out, out[-300:])
    run(["submit", "T02"], pproj)
    review(pproj, "T02", 1, "pass")
    run(["pass", "T02"], pproj)
    pol = json.loads(pp.read_text(encoding="utf-8"))
    pol["defaults"]["network"] = "full"
    pp.write_text(json.dumps(pol, ensure_ascii=False, indent=2), encoding="utf-8")
    check("改了项目默认值后 policy 立即反映", "任意联网" in run(["policy"], pproj).stdout)
    brief_and_report(pproj, "T03")
    out = run(["start", "T03"], pproj).stdout
    check("没写权限说明的任务用项目默认值", "联网：任意联网" in out, out[-300:])
    run(["submit", "T03"], pproj)
    review(pproj, "T03", 1, "pass")
    run(["pass", "T03"], pproj)
    r = run(["permit", "T01", "--approve", "--by", "user"], pproj, expect=1)
    check("以用户名义批准必须写原话", "原话" in r.stderr, r.stderr[-200:])
    r = run(["permit", "T01", "--approve", "--by", "manager"], pproj, expect=1)
    check("配置为必须问用户的条目，manager 不能直接批", "必须问用户" in r.stderr, r.stderr[-200:])
    out = run(["permit", "T01", "--approve", "--by", "user", "--note", "用户说可以改"], pproj).stdout
    check("问过用户后批准，并给出要抄进任务书的许可", "任意联网" in out and "C:/Windows/x" in out, out[-300:])
    t1 = tasks(pproj)["T01"]
    check("批准记录带批的人和条目", t1["grants"][-1]["by"] == "user" and len(t1["grants"][-1]["items"]) == 2, str(t1.get("grants"))[:200])
    j = jrun(["start", "T01"], pproj)
    perms = json.dumps(j["permissions"], ensure_ascii=False)
    check("批准后 start：许可里并入了刚批的两条", "任意联网" in perms and "C:/Windows/x" in perms, perms)
    brief_and_report(pproj, "T01", used=[{"category": "network", "value": "full", "what": "访问文档站"},
                                         {"category": "outside_write", "value": "C:/Windows/x", "what": "改了系统配置"},
                                         {"category": "external", "value": "git-push", "what": "顺手推送了"}])
    out = run(["submit", "T01"], pproj).stdout
    check("送审时发现许可之外的权限并提醒", "不在许可范围内" in out, out[-300:])
    review(pproj, "T01", 1, "pass")
    r = run(["pass", "T01"], pproj, expect=1)
    check("用了许可之外的权限 → 不能直接 pass", "越界" in r.stderr, r.stderr[-200:])
    run(["pass", "T01", "--perms-ok"], pproj)
    check("人工核实后可放行", tasks(pproj)["T01"]["status"] == "done")
    r = run(["doctor"], pproj)
    check("体检报出越界使用的权限", "许可之外的权限" in r.stdout and "T01" in r.stdout, r.stdout[-300:])

    print("== 20 权限：拒绝与自定义类别的申请 ==")
    p2 = copy.deepcopy(PERM_PLAN)
    p2["steps"].append({"id": "S2", "title": "b"})
    p2["tasks"] += [leaf("T04", "S2", "再申请", deps=["T01"]),
                    leaf("T05", "S2", "自定义申请", deps=["T01"])]
    write_plan(pproj, "plan-v2-tasks.json", p2)
    run(["import", "--apply", ".workflow/plans/plan-v2-tasks.json", "--version", "2"], pproj)
    plan_docs(pproj, 2)
    brief_and_report(pproj, "T04", status="need_permission", needs=[{"category": "network", "value": "full", "what": "访问文档站"}])
    run(["start", "T04"], pproj)
    j = jrun(["hold", "T04"], pproj)
    check("新任务申请联网：manager 可批", j["request"][0]["approver"] == "manager")
    run(["permit", "T04", "--deny"], pproj, expect=2)
    check("拒绝必须给理由", True)
    j = jrun(["permit", "T04", "--deny", "不让联网"], pproj)
    check("拒绝 → 打回修改", j["decision"] == "deny" and tasks(pproj)["T04"]["status"] == "rework")
    full_pass(pproj, "T04")
    brief_and_report(pproj, "T05", status="need_permission", needs=[{"category": "custom", "value": "device", "what": "连接真机"}])
    run(["start", "T05"], pproj)
    j = jrun(["hold", "T05"], pproj)
    check("自定义类别按登记的审批人判定（问用户）", j["request"][0]["approver"] == "user", str(j["request"]))
    out = run(["permit", "T05", "--approve", "--by", "user", "--note", "用户说可以连"], pproj).stdout
    check("批准自定义类别，并写出额外许可", "额外许可" in out, out[-300:])
    t5 = tasks(pproj)["T05"]
    check("自定义类别按名字记进批准记录", t5["grants"][-1]["items"][0]["category"] == "custom:device", str(t5["grants"]))
    j = jrun(["start", "T05"], pproj)
    check("批准后许可里有了这个自定义类别", "连接真机" in json.dumps(j["permissions"], ensure_ascii=False), str(j["permissions"]))
    d = jrun(["doctor"], pproj)
    check("权限项目体检通过", d["ok"] is True, str([p["message"] for p in d["problems"]])[:300])

    # ---------------- 模型分配 ----------------
    print("\n== 21 中档 worker 用 high 还是 max，由计划决定 ==")
    mproj = new_proj(tmp, "模型项目")
    run(["session-register", "--role", "manager"], mproj)
    MP = {"steps": [{"id": "S1", "title": "a"}], "tasks": [
        leaf("T01", "S1", "普通中档", "mid"),
        leaf("T02", "S1", "深度中档", "mid", effort="max"),
        leaf("T03", "S1", "重任务", "heavy"),
        leaf("T04", "S1", "轻任务"),
    ]}
    write_plan(mproj, "plan-v1-tasks.json", MP)
    j = jrun(["import", ".workflow/plans/plan-v1-tasks.json"], mproj)
    check("不写 effort 或只在中档上写：没有提醒也没有错误", not any(w["code"] in ("W06", "E35") for w in j["warnings"]))
    bad = copy.deepcopy(MP)
    bad["tasks"][0]["effort"] = "ultra"
    write_plan(mproj, "bad-effort-plan-v1-tasks.json", bad)
    r = run(["import", ".workflow/plans/bad-effort-plan-v1-tasks.json"], mproj, expect=1)
    check("effort 取值不合法被拒（E35）", "E35" in r.stderr, r.stderr[-200:])
    bad = copy.deepcopy(MP)
    bad["tasks"][2]["effort"] = "max"
    write_plan(mproj, "bad-effort-plan-v1-tasks.json", bad)
    r = run(["import", ".workflow/plans/bad-effort-plan-v1-tasks.json"], mproj)
    check("重任务上写 effort：只提醒会忽略，不拦（W06）", "W06" in r.stdout, r.stdout[-200:])
    run(["import", "--apply", ".workflow/plans/plan-v1-tasks.json"], mproj)
    plan_docs(mproj, 1)
    run(["phase-set", "executing"], mproj)
    out = run(["perms", "T02"], mproj).stdout
    check("perms 标出这是深度思考的中档任务，并给出该用的 worker", "深度思考" in out and "dev-team-worker-mid-max" in out, out[-300:])
    expected = {"T01": "dev-team-worker-mid", "T02": "dev-team-worker-mid-max",
                "T03": "dev-team-worker-heavy", "T04": "dev-team-worker-light"}
    for tid in ("T01", "T02", "T03", "T04"):
        nxt = jrun(["next"], mproj)
        check(f"next 给 {tid} 选的 worker 正确", nxt["batch"][0]["id"] == tid and nxt["batch"][0]["role"] == expected[tid], str(nxt["batch"][:1]))
        brief_and_report(mproj, tid)
        out = run(["start", tid], mproj).stdout
        check(f"start 提示用 {expected[tid]}", f"用 {expected[tid]} 去做" in out, out[-200:])
        run(["submit", tid], mproj)
        review(mproj, tid, 1, "pass")
        run(["pass", tid], mproj)
    out = run(["models"], mproj).stdout
    check("models 列出各类角色的模型和牵头对话要用的模型编号",
          "GLM-5.3-Flash" in out and "GLM-5.3" in out and "GLM-5.3$low" in out and "low" in out, out[-400:])
    j = jrun(["models", "--plan", "start"], mproj)
    check("start 套餐没有 GLM-5.3：牵头对话的模型用它最强的一档顶替",
          j["lead_model"] == "account:bigmodel-start-plan/glm-5.4$low", str(j.get("lead_model")))

    # ---------------- 呼叫与值班：收件箱、通知、答复 ----------------
    os.environ["ZCODE_LOG_DIR"] = str(tmp / "zcode-logs")  # 隔离：测试不读用户真实的 ZCode 运行日志
    os.environ["DEV_TEAM_AGENTS_DIR"] = str(tmp / "agents-installed")
    W = load_wf()
    hproj = new_proj(tmp, "呼叫项目")
    run(["session-register", "--role", "manager"], hproj)
    write_plan(hproj, "plan-v1-tasks.json", PLAN_V1)
    j = jrun(["import", "--apply", ".workflow/plans/plan-v1-tasks.json"], hproj)
    topo = hproj / ".workflow" / "plans" / "plan-v1-topology.md"
    topo_text = topo.read_text(encoding="utf-8")
    check("导入时自动补一份拓扑文档", "# 计划 v1 拓扑" in topo_text and "## 小步骤" in topo_text and "第 1 波" in topo_text and "牵头 S2" in topo_text, topo_text[:300])
    plan_docs(hproj, 1)
    run(["phase-set", "executing"], hproj)
    run(["session-register", "--role", "lead", "--step", "S2"], hproj, sid=LEAD)

    print("\n== 22 收件箱、通知、答复 ==")
    r = run(["tell", "--to", "manager", "--text", "x"], hproj, sid="sess-nobody", expect=1)
    check("没登记的对话不能留消息", "先运行 session-register" in r.stderr, r.stderr[-120:])
    run(["tell", "--to", "manager", "--text", "x", "--kind", "bogus"], hproj, expect=2)
    check("--kind 只接受规定的几种", True)
    run(["tell", "--text", "x"], hproj, expect=2)
    check("留消息必须写明给谁", True)
    r = run(["session-register", "--role", "planner", "--id", "abc-123"], hproj, sid=PLANNER)
    check("登记不是 sess_… 格式的编号时提醒对话工具用不了", "不是 sess_… 的格式" in r.stdout, r.stdout[-200:])
    run(["session-update", "--id", "abc-123", "--status", "closed"], hproj)
    out = run(["tell", "--to", "manager", "--kind", "ask_user", "--task", "T03", "--text", "A 还是 B，请用户定"], hproj, sid=LEAD).stdout
    check("留消息：写进收件箱；对方编号是旧格式时说明发不了、请用户重开", "已写入收件箱" in out and "不是 sess_… 格式" in out and "wf.py inbox" in out, out[-300:])
    PID = "sess_11111111-2222-3333-4444-555555555555"
    run(["session-register", "--role", "planner", "--id", PID], hproj, sid=PLANNER)
    out = run(["tell", "--to", "planner", "--kind", "info", "--text", "x"], hproj).stdout
    check("留消息：对方编号有效时，提示 OpenSession 后补发，或不动界面等它上线读", "sessionId = " + PID in out and "OpenSession" in out and "SendToSession" in out and "不想切界面" in out, out[-300:])
    run(["session-update", "--id", PID, "--status", "closed"], hproj)
    check("收件箱文件落在 .workflow/inbox/", (hproj / ".workflow" / "inbox" / "manager.jsonl").exists())
    mgr = next(s for s in json.loads((hproj / ".workflow" / "sessions.json").read_text(encoding="utf-8"))["sessions"] if s["id"] == MANAGER)
    check("收信方的登记上记下了最近一次被通知的时间", bool(mgr.get("last_told")), str(mgr))
    j = jrun(["inbox"], hproj)
    check("收件箱：未读 1 条、待答复 1 条", j["unread"] == 1 and j["asks"] == [1], str(j))
    check("收件箱：要带回答复的事给出 reply 的做法", "wf.py reply 1" in run(["inbox", "--all"], hproj).stdout)
    j = jrun(["inbox"], hproj)
    check("读过就算已读", j["unread"] == 0 and j["asks"] == [1], str(j))
    state = (hproj / ".workflow" / "STATE.md").read_text(encoding="utf-8")
    check("现状卡列出等用户答复的事", "等用户答复" in state and "请用户定" in state, state[-400:])
    d = jrun(["doctor"], hproj)
    check("体检提醒：有等用户答复的事、总调度监视器不足两个",
          any("等用户答复" in p["message"] for p in d["problems"]) and any("值班监视器" in p["message"] for p in d["problems"]), str([p["message"] for p in d["problems"]])[:400])
    out = run(["reply", "1", "--note", "用 A", "--decision", "方案 A"], hproj).stdout
    dec = (hproj / ".workflow" / "decisions.md").read_text(encoding="utf-8")
    check("答复记进 decisions.md 并标为已答复", "用 A" in dec and "方案 A" in dec and "wf.py tell --to lead:S2" in out, out[-200:])
    check("答复后不再有待答复的事", jrun(["inbox", "--all"], hproj)["asks"] == [])
    r = run(["reply", "1", "--note", "再来一次"], hproj, expect=1)
    check("已经答复过的事不能重复答复", "答复过" in r.stderr, r.stderr[-160:])
    out = run(["tell", "--to", "planner", "--text", "x"], hproj).stdout
    check("规划对话不在：提示转告并留在收件箱", "规划对话现在不在" in out, out[-200:])
    out = run(["tell", "--to", "lead:NOPE", "--text", "x"], hproj).stdout
    check("牵头位置没有在用的对话：提示转告总调度", "没有在用的牵头对话" in out, out[-200:])
    r = run(["next", "--actor", "manager"], hproj, expect=1)
    check("--actor 传角色名被拒并说明原因", "--actor 要传对话编号" in r.stderr, r.stderr[-160:])
    j = jrun(["next", "--step", "S2"], hproj, sid=LEAD)
    check("牵头 next：任务在等别处的前置时说清楚，不说「看哪里不对」", j["kind"] == "wait-deps" and "T01" in j["message"] and "T03" in j["message"], str(j)[:300])
    out = run(["tell", "--to", "lead:S2", "--kind", "info", "--text", "可以开了"], hproj).stdout
    check("给牵头留消息：对方编号是旧格式时说明发不了、请用户重开", "已写入收件箱" in out and "不是 sess_… 格式" in out, out[-200:])
    check("牵头读自己的收件箱", jrun(["inbox"], hproj, sid=LEAD)["unread"] == 1)
    out = run(["watchers"], hproj, sid=LEAD).stdout
    check("watchers：本对话不足两个时给出启动命令", "不足两个" in out and "wf.py\" watch" in out, out[-300:])
    out = run(["watchers"], hproj).stdout
    check("watchers：别的对话监视器不足两个时提醒去过问", "牵头 S2" in out and "tell --to lead:S2" in out, out[-400:])
    out = run(["woke"], hproj).stdout
    check("woke：还没被叫醒过时如实说", "还没有被监视器叫醒过" in out, out[-200:])

    print("== 23 额度 ==")
    check("quota：一开始没有在等额度的记录", jrun(["quota"], hproj)["active"] == [])
    r = run(["quota", "--until", "乱写"], hproj, expect=1)
    check("quota：时间写错了被拒", "看不懂这个时间" in r.stderr, r.stderr[-120:])
    run(["quota", "--until", "2099-01-01 00:00:00", "--note", "测试额度"], hproj)
    j = jrun(["next"], hproj)
    check("不知道是哪个套餐用尽：保守起见不派发", j["kind"] == "quota" and "现在不派发" in j["message"], str(j)[:200])
    check("现状卡和网页看板数据里都有额度情况",
          "额度用尽" in (hproj / ".workflow" / "STATE.md").read_text(encoding="utf-8") and "quota_line" in (hproj / ".workflow" / "board-data.js").read_text(encoding="utf-8"))
    run(["quota", "--clear"], hproj)
    run(["quota", "--until", "2099-01-01 00:00:00", "--provider", "account:some-other-plan"], hproj)
    j = jrun(["next"], hproj)
    check("别的套餐用尽（worker 不用它）：照常派发", j["kind"] in ("task", "group") and j["batch"], str(j)[:200])
    coding = W.PLANS["coding"]["provider"]
    run(["quota", "--until", "2099-01-01 00:00:00", "--provider", coding, "--note", "worker 的套餐"], hproj)
    j = jrun(["next"], hproj)
    check("worker 用的套餐用尽：不派发，并提示监视器到点叫醒", j["kind"] == "quota" and "值班监视器" in j["message"], str(j)[:200])
    check("额度记录上记着 worker 用不用这个套餐", raw_data(hproj)["quota"][coding]["workers"] is True and raw_data(hproj)["quota"]["account:some-other-plan"]["workers"] is False)
    check("next 的做法提示", "wf.py watchers" in run(["next"], hproj).stdout and "wf.py quota --clear" in run(["next"], hproj).stdout)
    j = jrun(["quota"], hproj)
    check("quota 能看到两条在等的记录", len(j["active"]) == 2, str(j["active"])[:200])
    run(["quota", "--clear"], hproj)
    check("clear 之后恢复派发", jrun(["next"], hproj)["kind"] != "quota")
    cases = [
        ("[1308][已达到 5 小时的使用上限。您的限额将在 2026-12-08 03:28:35 重置。]", "quota", "2026-12-08T03:28:35"),
        ("[1310][您已达到每周/每月使用上限，您的限额将在 2026-12-12 00:01:00 重置。]", "quota", "2026-12-12T00:01:00"),
        ("Start Plan 余额不足，请切换模型或订阅 Coding Plan。", "balance", None),
        ("模型繁忙，请稍后重试或切换模型。", "transient", None),
        ("[1302][您的账户已达到速率限制，请您控制请求频率][20261208043135]", "transient", None),
    ]
    for text, kind, reset in cases:
        got = W.classify_limit(text)
        check(f"限流分类：{text[:14]}…", got == (kind, reset), str(got))
    check("时间说法", W.age_text(0.5) == "不到 1 分钟" and W.age_text(75) == "1 小时15 分钟" and W.mins_text(15) == "15 分钟" and W.mins_text(0.5) == "30 秒")
    check("重试的退避：没失败过按平常间隔，失败过一次比一次久，最长 30 分钟",
          W.retry_hold(4, {}, False) == 4 and W.retry_hold(4, {"retry_n": 1}, True) == 16 and W.retry_hold(4, {"retry_n": 9}, True) == 30)
    check("判定窗口：缺省 30 秒；重试间隔很短时不超过重试间隔",
          W.fresh_window(W.DEFAULT_CONFIG) == 30 and W.fresh_window({"watch_poll_seconds": 2, "watch_retry_minutes": 0.5}) == 15)

    print("== 24 读 ZCode 的运行日志 ==")
    logs = tmp / "zcode-logs"
    logs.mkdir(exist_ok=True)
    nowz = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    reset = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    LINES = {
        "ok": {"event": "model.request.completed", "message": "Model request completed", "timestamp": nowz, "sessionId": MANAGER, "context": {"providerId": "account:mine", "modelId": "M"}},
        "started": {"event": "model.request.started", "message": "Model request started", "timestamp": nowz, "sessionId": "sess_subagent_agent_agent_w1",
                    "context": {"agentType": "dev-team-worker-mid", "parentSessionId": MANAGER, "agentId": "agent_w1"}},
        "quota": {"event": "model.request.failed", "message": "Model request attempt failed", "timestamp": nowz, "sessionId": "sess_subagent_agent_agent_w1",
                  "context": {"reason": "rate_limited", "retryable": False, "attempt": 1, "maxAttempts": 11, "providerId": "account:other", "modelId": "W",
                              "statusMessage": f"[1308][已达到 5 小时的使用上限。您的限额将在 {reset} 重置。]"}},
        "busy": {"event": "model.request.failed", "message": "Model request attempt failed", "timestamp": nowz, "sessionId": "sess_subagent_agent_agent_dbg",
                 "context": {"reason": "rate_limited", "retryable": False, "attempt": 1, "maxAttempts": 11, "providerId": "account:mine", "modelId": "M",
                             "statusMessage": "模型繁忙，请稍后重试或切换模型。"}},
        "retry": {"event": "model.request.failed", "message": "Model request attempt failed", "timestamp": nowz, "sessionId": "sess_subagent_agent_agent_w2",
                  "context": {"reason": "timeout", "retryable": True, "attempt": 2, "maxAttempts": 11, "providerId": "account:mine", "statusMessage": "timeout"}},
        "cancel": {"event": "model.request.failed", "message": "Model request attempt failed", "timestamp": nowz, "sessionId": MANAGER,
                   "context": {"reason": "cancelled", "retryable": False, "attempt": 1, "maxAttempts": 11, "statusMessage": "Model request was cancelled."}},
        "noise": {"event": "tool.call", "message": "something else", "timestamp": nowz, "sessionId": MANAGER, "context": {}},
    }
    log_path = logs / f"zcode-{datetime.now():%Y-%m-%d}.jsonl"
    log_path.write_text("".join(json.dumps(LINES[k], ensure_ascii=False) + "\n" for k in ("noise", "ok", "started", "quota", "busy", "retry", "cancel")), encoding="utf-8")
    got = W.parse_scan_line(json.dumps(LINES["ok"]).encode(), MANAGER)
    check("本对话一次成功的请求：读出套餐和成功时间", [g[0] for g in got] == ["provider", "owner_ok"] and got[0][1] == "account:mine", str(got))
    got = W.parse_scan_line(json.dumps(LINES["quota"]).encode(), MANAGER)
    check("worker 的额度失败：带套餐、恢复时间、worker 编号，并且是当场失败", got[0][0] == "failed" and got[0][1]["reset"] == reset.replace(" ", "T") and got[0][1]["agent"] == "agent_w1" and got[0][1]["fatal"], str(got)[:300])
    got = W.parse_scan_line(json.dumps(LINES["busy"]).encode(), MANAGER)
    check("模型繁忙不重试：算当场失败", got[0][0] == "busy" and got[0][1]["fatal"], str(got)[:200])
    got = W.parse_scan_line(json.dumps(LINES["retry"]).encode(), MANAGER)
    check("超时会自动重试：不算当场失败", got[0][0] == "busy" and not got[0][1]["fatal"], str(got)[:200])
    check("被取消的请求不算失败", W.parse_scan_line(json.dumps(LINES["cancel"]).encode(), MANAGER) == [])
    check("无关的行直接跳过", W.parse_scan_line(json.dumps(LINES["noise"]).encode(), MANAGER) == [])
    check("只处理完整的行", W.scan_log_chunk(json.dumps(LINES["ok"]).encode() + b"\n" + b'{"partial": ', MANAGER)[1] == len(json.dumps(LINES["ok"]).encode()) + 1)
    st = W.scan_tail([log_path], MANAGER)
    check("回头看日志尾部：本对话的套餐、各子 agent 的最后一次活动和它的父对话",
          st["provider"] == "account:mine" and st["agent_fail"]["agent_w1"]["kind"] == "quota" and st["agent_fail"]["agent_dbg"]["kind"] == "transient"
          and st["agent_meta"]["agent_w1"] == ("dev-team-worker-mid", MANAGER) and st["busy"]["account:mine"] == st["agent_fail"]["agent_dbg"]["ms"],
          str((st["provider"], st["agent_fail"], st["agent_meta"], st["busy"]))[:400])
    check("运行日志里的世界时时间能换算", abs(W.iso_ms(nowz) / 1000 - time.time()) < 60)
    j = jrun(["quota"], hproj)
    check("quota 列出日志里最近的额度记录", any(r["provider"] == "account:other" and r["n"] == 1 for r in j["recent"]), str(j["recent"])[:300])
    scan = W.LogScan(MANAGER)
    check("增量读取启动时不清空已有的认识", scan.provider == "account:mine" and "agent_w1" in scan.agent_fail)
    check("刚启动时没有新事件", scan.poll() == [])
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(LINES["quota"], ensure_ascii=False).replace("account:other", "account:third") + "\n")
    ev = scan.poll()
    check("之后只读新写进来的行", len(ev) == 1 and ev[0]["provider"] == "account:third" and scan.poll() == [], str(ev)[:200])

    print("== 25 监视器的判断（不启动进程） ==")

    def fake_scan(**kw):
        base = dict(provider=None, owner_ok_ms=0.0, owner_fail_ms=0.0, owner_fail_kind="", busy={}, agent_ms={}, agent_fail={}, agent_meta={})
        base.update(kw)
        return SimpleNamespace(**base)

    def wctx(role="manager", sid=MANAGER, step=None, group=None):
        """照 cmd_watch 的样子造一个监视器的上下文（监视器启动时是什么样，这里就是什么样）。"""
        prj = W.Project(hproj)
        actor = {"role": role, "step": step, "group": group, "label": f"{role}({step}) {sid}"}
        slot = W.actor_slot(actor)
        data = prj.load()
        ctx = {
            "owner": sid, "slot": slot, "role": role, "actor_label": actor["label"], "scope": W.watch_scope(data, actor),
            "journal_pos": prj.journal.stat().st_size, "inbox_seen": {m["n"] for m in W.read_inbox(prj.wf, slot) if not m.get("read_at")},
            "last_activity": W.journal_last_activity(prj), "alarmed": set(), "down_told": set(), "helper_told": set(), "silent_told": set(),
            "quota": {}, "active": False, "heartbeat_min": 30, "hb_anchor": time.time(), "max_hours": 12, "expire_at": time.time() + 3600,
            "started_iso": W.ts(), "started_ms": time.time() * 1000,
        }
        return prj, ctx

    def patch_task(tid, **fields):
        data = raw_data(hproj)
        for t in data["tasks"]:
            if t["id"] == tid:
                t.update(fields)
        (hproj / ".workflow" / "tasks.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def set_cfg(**kv):
        cpath = hproj / ".workflow" / "config.json"
        c = json.loads(cpath.read_text(encoding="utf-8"))
        c.update(kv)
        cpath.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")

    def kinds(rs):
        return [r["reason"] for r in rs]

    def fail_now(kind="quota"):
        return {"ms": time.time() * 1000, "kind": kind, "reset": (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"), "message": "[1308] 上限"}

    prj, ctx = wctx(role="lead", sid=LEAD, step="S2")
    check("牵头的监视器只盯自己范围的直接任务", ctx["scope"] == {"T03", "T04", "T05", "T06", "T07"}, str(ctx["scope"]))
    prj, ctx = wctx()
    run(["tell", "--to", "manager", "--kind", "info", "--text", "第一条"], hproj, sid=LEAD)
    rs = W.watch_collect(prj, ctx, [], fake_scan())
    check("收件箱有新消息 → 叫醒", kinds(rs) == ["inbox"] and "收件箱有新消息" in W.wake_report(prj, ctx, {"reason": "inbox", "all": rs}), str(rs)[:200])
    check("同一条消息不重复报", W.watch_collect(prj, ctx, [], fake_scan()) == [])
    prj, ctx = wctx()
    run(["block", "T03", "--reason", "口径不清"], hproj, sid=LEAD)
    rs = W.watch_collect(prj, ctx, [], fake_scan())
    check("账本里出现别人记的阻塞 → 叫醒总调度", kinds(rs) == ["journal"] and rs[0]["items"][-1]["action"] == "block", str(rs)[:300])
    check("流水游标推进后不再报", W.watch_collect(prj, ctx, [], fake_scan()) == [])
    prj, ctx = wctx(role="lead", sid=LEAD, step="S2")
    run(["unblock", "T03"], hproj, sid=LEAD)
    check("自己记的账不叫醒自己", W.watch_collect(prj, ctx, [], fake_scan()) == [])
    run(["phase-set", "paused"], hproj)
    prj, ctx = wctx()
    check("项目暂停：监视器该退出", W.watch_collect(prj, ctx, [], fake_scan()) == [{"reason": "phase", "phase": "paused"}])
    run(["phase-set", "executing"], hproj)
    prj, ctx = wctx()
    until = (datetime.now() + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S")
    ev = {"reset": until, "provider": "account:mine", "message": "[1308] 上限", "agent": "", "session": "sess_other"}
    rs = W.watch_collect(prj, ctx, [ev], fake_scan(provider="account:mine"))
    check("本对话的套餐额度用尽：不叫醒，原地等到点（对话靠它保持在线）", rs == [] and ctx["quota_waiting"] is True, str(rs))
    check("顺手把额度记在账上", raw_data(hproj).get("quota", {}).get("account:mine", {}).get("until") == until.replace(" ", "T"), str(raw_data(hproj).get("quota")))
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [dict(ev, provider="account:other")], fake_scan(provider="account:mine"))
    check("别的套餐用尽：立刻叫醒并记账", kinds(rs) == ["quota_other"] and raw_data(hproj)["quota"].get("account:other") is not None, str(rs)[:200])
    check("额度的事只报一次", W.watch_collect(prj, ctx, [], fake_scan(provider="account:mine")) == [])
    prj, ctx = wctx()
    old = (datetime.now() - timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%S")
    rs = W.watch_collect(prj, ctx, [dict(ev, reset=old, provider="account:mine")], fake_scan(provider="account:mine"))
    check("恢复时间已过：以「额度恢复」叫醒", kinds(rs) == ["quota"] and "额度上限预计" in W.wake_report(prj, ctx, {"reason": "quota", "all": rs}), str(rs)[:200])
    run(["quota", "--clear"], hproj)
    brief_and_report(hproj, "T01")
    run(["start", "T01", "--agent", "agent_t01"], hproj)
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan(agent_fail={"agent_t01": fail_now()}))
    check("worker 当场失败 → 叫醒，并说清是哪个任务、为什么", kinds(rs) == ["worker_down"] and "T01" in W.wake_report(prj, ctx, {"reason": "worker_down", "all": rs}), str(rs)[:300])
    check("「worker 已停」记在任务上，也记进流水", tasks(hproj)["T01"].get("worker_down", {}).get("kind") == "quota" and any(e.get("action") == "worker_down" for e in prj.journal_entries()))
    j = jrun(["next"], hproj)
    check("next 不再傻等它的通知，而是给出处理办法", j["kind"] == "worker-down" and "T01" in j["message"] and "不要重派" in j["message"], str(j)[:300])
    prj, ctx = wctx()
    check("已记过的不再重复报", "worker_down" not in kinds(W.watch_collect(prj, ctx, [], fake_scan(agent_fail={"agent_t01": fail_now()}))))
    prj, ctx = wctx(role="lead", sid=LEAD, step="S2")
    check("不归牵头管的任务，牵头的监视器不出声", W.watch_collect(prj, ctx, [], fake_scan(agent_fail={"agent_t01": fail_now()})) == [])
    run(["start", "T01", "--agent", "agent_t01b"], hproj)
    check("重新派发后标记作废", "worker_down" not in tasks(hproj)["T01"] and jrun(["next"], hproj)["kind"] != "worker-down")
    full_pass(hproj, "T01")
    set_cfg(watch_reply_minutes=15)
    (hproj / ".workflow" / "tasks" / "T03-brief.md").write_text("# T03\n", encoding="utf-8")
    run(["start", "T03", "--agent", "agent_t03"], hproj, sid=LEAD)
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan(agent_fail={"agent_t03": fail_now()}))
    check("归牵头管的 worker 停了：总调度先不叫醒，账上记着", "worker_down" not in kinds(rs) and tasks(hproj)["T03"].get("worker_down"), str(rs)[:300])
    j = jrun(["next"], hproj)
    check("总调度 next：等牵头处理并报告", j["kind"] == "lead-working" and "worker 已经停了" in j["message"], str(j)[:300])
    set_cfg(watch_reply_minutes=0)
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan())
    check("牵头迟迟没动静 → 叫醒总调度去过问", "lead_silent" in kinds(rs) and "tell --to lead:S2" in W.wake_report(prj, ctx, {"reason": "lead_silent", "all": rs}), str(rs)[:300])
    run(["inbox"], hproj, sid=LEAD)
    prj, ctx = wctx()
    check("牵头醒着并在处理 → 不去过问", "lead_silent" not in kinds(W.watch_collect(prj, ctx, [], fake_scan())))
    check("牵头 next：直接给出处理办法", jrun(["next", "--step", "S2"], hproj, sid=LEAD)["kind"] == "worker-down")
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan(agent_fail={"agent_dbg": fail_now("transient")}, agent_meta={"agent_dbg": ("dev-team-debugger", MANAGER)}))
    check("审查员等帮手当场失败 → 叫醒它的父对话", "helper_down" in kinds(rs) and next(r for r in rs if r["reason"] == "helper_down")["items"][0]["type"] == "dev-team-debugger", str(rs)[:300])
    prj, ctx = wctx()
    check("不是本对话派出的帮手不报", "helper_down" not in kinds(W.watch_collect(prj, ctx, [], fake_scan(agent_fail={"agent_x": fail_now("transient")}, agent_meta={"agent_x": ("dev-team-debugger", "sess_other")}))))
    set_cfg(watch_reply_minutes=15)
    run(["tell", "--to", "lead:S2", "--kind", "info", "--text", "第二条"], hproj)
    prj, ctx = wctx()
    check("消息刚发出、还没到过问的时间：不出声", "unheard" not in kinds(W.watch_collect(prj, ctx, [], fake_scan())))
    set_cfg(watch_reply_minutes=0)
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan())
    report = W.wake_report(prj, ctx, {"reason": "unheard", "all": rs})
    check("发出的消息一直没人读、对方也没运行过 → 叫醒去重发",
          "unheard" in kinds(rs) and "牵头 S2" in report and "重新开一个牵头对话" in report, report[-400:])
    set_cfg(watch_reply_minutes=15, watch_stall_minutes=60)
    two_hours_ago = (W.parse_ts(W.ts()) - timedelta(hours=2)).isoformat()
    ninety_ago = (W.parse_ts(W.ts()) - timedelta(minutes=90)).isoformat()
    patch_task("T02", status="doing", started_at=two_hours_ago, actor="x")
    patch_task("T04", status="doing", started_at=ninety_ago, actor="x")
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan())
    stalled = [i["id"] for i in next((r for r in rs if r["reason"] == "stall"), {"items": []})["items"]]
    check("直管任务太久没动静 → 停摆", "T02" in stalled, str(rs)[:300])
    check("归牵头管的任务，总调度隔得更久才过问", "T04" not in stalled, str(stalled))
    patch_task("T02", agent="agent_t02")
    prj, ctx = wctx()
    check("账本久没动，但它的 worker 刚刚还在请求模型：不算停摆", "stall" not in kinds(W.watch_collect(prj, ctx, [], fake_scan(agent_ms={"agent_t02": time.time() * 1000}))))
    patch_task("T02", status="todo", agent=None, started_at=None)
    patch_task("T04", status="todo", started_at=None)
    prj, ctx = wctx()
    st_path = hproj / ".workflow" / ".watch" / f"manager.{os.getpid()}.json"
    W.save_watch_state(st_path, {"pid": 99999999, "owner": MANAGER, "slot": "manager", "started_at": W.ts(), "tick_ms": int(time.time() * 1000),
                                 "wake": {"at": W.ts(), "at_ms": int(time.time() * 1000) - 600_000, "detail": {"reason": "heartbeat"}, "retry_n": 0}, "exited": True})
    saved = json.loads(st_path.read_text(encoding="utf-8"))
    check("监视器的状态文件能正常写出", saved["wake"]["detail"]["reason"] == "heartbeat" and "_path" not in saved)
    rs = W.watch_collect(prj, ctx, [], fake_scan())
    check("上一次叫醒没人处理 → 重新叫醒", kinds(rs) == ["retry"] and rs[0]["retry_n"] == 0, str(rs)[:300])
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan(owner_ok_ms=time.time() * 1000 - 300_000))
    check("叫醒之后本对话跑过模型请求：说明它醒着，不重复叫", "retry" not in kinds(rs), str(rs)[:200])
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan(owner_fail_ms=time.time() * 1000 - 300_000, owner_fail_kind="quota"))
    check("那一轮在模型那里失败过：记为第几次重试", "retry" in kinds(rs) and next(r for r in rs if r["reason"] == "retry")["retry_n"] == 1, str(rs)[:200])
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan(provider="account:mine", busy={"account:mine": time.time() * 1000},
                                                 owner_fail_ms=time.time() * 1000 - 300_000, owner_fail_kind="transient"))
    check("那一轮失败了、套餐还在报忙：先不重复叫（本对话靠这个监视器保持在线）", "retry" not in kinds(rs), str(rs)[:200])
    st_path.unlink()
    prj, ctx1 = wctx()
    _, ctx2 = wctx()
    s1 = {"pid": os.getpid(), "owner": MANAGER, "slot": "manager", "_path": hproj / ".workflow" / ".watch" / "manager.1.json"}
    s2 = {"pid": os.getpid(), "owner": MANAGER, "slot": "manager", "_path": hproj / ".workflow" / ".watch" / "manager.2.json"}
    run(["tell", "--to", "manager", "--kind", "info", "--text", "第三条"], hproj, sid=LEAD)
    rs1 = W.watch_collect(prj, ctx1, [], fake_scan())
    rs2 = W.watch_collect(prj, ctx2, [], fake_scan())
    before1, before2 = {k: set(ctx1[k]) for k in W.ONE_SHOT}, {k: set(ctx2[k]) for k in W.ONE_SHOT}
    check("两个监视器同时发现：第一个抢到叫醒", W.try_claim(prj, ctx1, s1, {"reason": "inbox", "all": rs1}, time.time(), before1) is True)
    real_getpid, os.getpid = os.getpid, lambda: 424242  # 假装自己是另一个进程
    try:
        lost = W.try_claim(prj, ctx2, s2, {"reason": "inbox", "all": rs2}, time.time(), before2)
    finally:
        os.getpid = real_getpid
    check("第二个不重复叫，但把游标推过去", lost is False and ctx2["inbox_seen"] >= ctx1["inbox_seen"] and not s2["_path"].exists())
    check("在跑的监视器数得出来", W.live_watchers(prj.wf).get("manager") == 1, str(W.live_watchers(prj.wf)))
    W.ack_wakes(prj, MANAGER)
    check("刚叫醒、还没被处理的回执留着（重试要靠它）", s1["_path"].exists())
    d = json.loads(s1["_path"].read_text(encoding="utf-8"))
    d["wake"]["at_ms"] = int(time.time() * 1000) - 10_000
    W.save_watch_state(s1["_path"], d)
    W.ack_wakes(prj, MANAGER)
    check("本对话一运行 wf.py：处理完的回执清掉", not s1["_path"].exists())
    W.touch_session(prj, LEAD)
    check("记下对话最近一次运行 wf.py 的时间", W.last_seen_ms(prj, LEAD) > 0 and "wf.py" in W.seen_text(prj, LEAD))
    check("别的对话监视器不足两个：列出来", W.weak_watchers(prj, "manager") == [("lead:S2", 0)], str(W.weak_watchers(prj, "manager")))

    print("== 25b 该出面而闲着（nudge，代替定时复查） ==")
    check("默认不开定时复查（叫醒必带具体原因）", W.DEFAULT_CONFIG["watch_heartbeat_minutes"] == 0)
    # 造一个总调度真的能行动的状态：S2 全部完成、牵头对话关闭，只剩 T02 待派
    for tid in ("T03", "T04", "T05", "T06", "T07"):
        patch_task(tid, status="done", finished_at=W.ts())
    run(["session-update", "--id", LEAD, "--status", "closed"], hproj, sid=LEAD)
    now_s = time.time()
    os.utime(W.seen_path(prj, MANAGER), (now_s - 3600_000, now_s - 3600_000))  # 一小时没活动
    prj, ctx = wctx()
    rs = W.watch_collect(prj, ctx, [], fake_scan())
    nudge = next((r for r in rs if r["reason"] == "nudge"), None)
    check("对话闲着、状态停在能行动的一步 → 叫醒接上", nudge is not None and nudge.get("sig"), str(kinds(rs)))
    (hproj / ".workflow" / ".watch" / "manager.nudge").write_text(nudge["sig"] + "\n", encoding="utf-8")
    check("同一个状态不重复叫（签名落盘）", "nudge" not in kinds(W.watch_collect(prj, ctx, [], fake_scan())))
    W.touch_session(prj, MANAGER)
    check("对话刚活动过（在忙）不打扰", "nudge" not in kinds(W.watch_collect(prj, ctx, [], fake_scan())))
    run(["block", "T02", "--reason", "nudge 测试"], hproj)
    os.utime(W.seen_path(prj, MANAGER), (now_s - 3600_000, now_s - 3600_000))
    rs = W.watch_collect(prj, ctx, [], fake_scan())
    check("状态变了 → 新签名再叫一次", "nudge" in kinds(rs), str(kinds(rs)))
    run(["unblock", "T02"], hproj)
    for tid in ("T03", "T04", "T05", "T06", "T07"):
        patch_task(tid, status="doing" if tid == "T03" else "todo", finished_at=None)

    print("== 26 真跑监视器（两个一起，约 15 秒）==")
    set_cfg(watch_poll_seconds=1)
    run(["inbox"], hproj)  # 先把未读清掉，免得监视器一启动就为了旧消息叫醒
    wenv = {**os.environ, "ZCODE_SESSION_ID": MANAGER, "PYTHONIOENCODING": "utf-8"}
    wenv.pop("ZCODE_PROJECT_DIR", None)
    handles, procs = [], []
    for i in (1, 2):
        fo = open(hproj / f"watch{i}.log", "w", encoding="utf-8")
        handles.append(fo)
        procs.append(subprocess.Popen([sys.executable, "-I", str(WF), "watch", "--heartbeat", "5"], cwd=str(hproj), env=wenv, stdout=fo, stderr=subprocess.STDOUT))
    try:
        time.sleep(4)
        check("两个监视器都在跑", jrun(["watchers"], hproj)["mine"] == 2, str(jrun(["watchers"], hproj)["mine"]))
        run(["tell", "--to", "manager", "--kind", "ask_user", "--text", "A 还是 B"], hproj, sid=LEAD)
        deadline = time.time() + 20
        while time.time() < deadline and all(p.poll() is None for p in procs):
            time.sleep(0.5)
        exited = [p for p in procs if p.poll() is not None]
        check("收到消息后恰好一个监视器退出（把对话叫醒），另一个接着守", len(exited) == 1 and exited[0].returncode == 0 and any(p.poll() is None for p in procs), f"退出 {len(exited)} 个")
        time.sleep(6)
        for fo in handles:
            fo.flush()
        text = (hproj / "watch1.log").read_text(encoding="utf-8") + (hproj / "watch2.log").read_text(encoding="utf-8")
        check("叫醒报告写明了原因和做法", text.count("=== 值班监视器叫醒") == 1 and "收件箱有新消息" in text and "A 还是 B" in text and "wf.py inbox" in text, text[-500:])
        check("叫醒报告留了一份在 .watch 里，woke 能看", "收件箱有新消息" in run(["woke"], hproj).stdout)
        check("本对话处理过（运行了 wf.py）之后回执清掉，只剩一个在跑", jrun(["watchers"], hproj)["mine"] == 1 and "不足两个" in run(["watchers"], hproj).stdout)
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
        for fo in handles:
            fo.close()

    print("== 27 其它修正 ==")
    run(["block", "T02", "--reason", "开工前发现口径不清"], hproj)
    out = run(["decide", "T02", "--action", "fix", "--note", "按新口径"], hproj).stdout
    check("从没派发过的任务裁决为修改：回到待开始，按首次派发处理", tasks(hproj)["T02"]["status"] == "todo" and "从来没派发过" in out, out[-200:])
    (hproj / ".workflow" / "plans" / "plan-v1-explain.md").unlink()
    r = run(["doctor"], hproj, expect=1)
    check("体检只要求现行这一版计划的文件齐全", "plan-v1-explain.md" in r.stdout + r.stderr, (r.stdout + r.stderr)[-300:])
    plan_docs(hproj, 1)
    probs = jrun(["doctor"], hproj)["problems"]
    check("补齐后体检没有错误；还没开工的任务没有任务书、没有报告也不算问题",
          not any("缺少任务书" in p["message"] or "交付报告" in p["message"] or "现行计划 v1 缺少" in p["message"] for p in probs), str([p["message"] for p in probs])[:400])

    print()
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败清单：")
        for f in FAIL:
            print("  - " + f)
        return 1
    print("全部通过 ✔")
    return 0


if __name__ == "__main__":
    sys.exit(main())

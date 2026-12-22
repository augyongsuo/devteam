#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dev-team 自测：在临时目录里把 wf.py 的主要路径都走一遍。

三个临时项目：
- 主项目：初始化、不合规拓扑被拦、导入与自动分级、完整状态流转、并行组、计划更新、
  重任务 25% 规则、收尾停止与立即停止、恢复、体检、渲染、角色安装
- 父任务项目：Txx-xx 编号、父任务的校验与派发、牵头对话按父任务分工、整体依赖、状态推导
- 权限项目：权限说明校验、项目默认值、自定义类别、等权限、批准与拒绝、越界核对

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
from pathlib import Path

# Windows GBK 控制台打不出 ✓/✗，强制 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
WF = HERE / "wf.py"
MANAGER = "sess-manager-test"
PLANNER = "sess-planner-test"
LEAD = "sess-lead-test"
LEAD_G = "sess-lead-group-test"
LEAD_G2 = "sess-lead-group2-test"

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name if cond else f"{name} :: {detail}")
    print(("  ✓ " if cond else "  ✗ ") + name + ("" if cond else f"　[{detail}]"))


def run(args, cwd, sid=MANAGER, expect=0):
    env = dict(os.environ)
    env["DSH_SESSION_ID"] = sid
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
    # DSH/Python 3.13 组合下 tempfile.mkdtemp 生成的目录安全描述符不含用户授权，
    # 子目录创建会被拒。改用普通 mkdir（继承工作区正常 ACL）。
    tmp = Path.cwd() / f"dev-team-selftest-{int(time.time() * 1000) % 10**10}"
    tmp.mkdir()
    print(f"临时目录：{tmp}\n")
    proj = new_proj(tmp, "main-proj")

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

    print("== 15 角色说明与自检（DSH：无安装机制） ==")
    j = jrun(["setup", "--plan", "coding", "--dry-run"], proj)
    check("setup 是提示性命令且返回 ok", j["ok"] is True)
    check("setup 指向技能目录里的 roles", "roles" in j["roles_dir"].replace("\\", "/").split("/")[-2:])
    j = jrun(["check"], proj)
    check("自检通过：技能目录完整", j["ok"] is True, str(j["problems"])[:200])
    j = jrun(["setup", "--plan", "no-such"], proj, expect=1)
    check("未知套餐仍被拒绝", "只能是" in j["error"])
    j = jrun(["setup", "--plan", "coding"], proj)
    check("setup 可重复执行", j["ok"] is True)

    def header(name, key):
        m = re.search(rf"^{key}:\s*(.+)$", (HERE.parent / "roles" / f"{name}.md").read_text(encoding="utf-8"), re.M)
        return m.group(1).strip() if m else ""

    # 角色声明档位，运行时模型由项目方案提供。
    plan = jrun(["models", "--plan", "coding"], proj)
    want = {
        "auditor": ("standard", "gmodel", "high"),
        "debugger": ("standard", "gmodel", "high"),
        "worker-heavy": ("standard", "gmodel", "high"),
        "worker-mid": ("flash", "gfmodel", "high"),
        "worker-mid-max": ("flash", "gfmodel", "max"),
        "worker-light": ("light", "dfmodel", "low"),
    }
    for name, (tier, model, level) in want.items():
        got = (header(name, "model"), header(name, "thoughtLevel"), plan["provider"], plan[tier])
        expected = ("以派发方按项目 wf.py models 指定为准", level, "qoder", model)
        check(f"{name}：{model} / {level}", got == expected, str(got))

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
    check("models 列出思考强度档位与 lead 路由",
          "low" in out and "high" in out and "qoder" in out and "reasoning_effort=low" in out, out[-400:])
    j = jrun(["models", "--plan", "start"], mproj, expect=1)
    check("未知套餐被 models 拒绝", "只能是" in j["error"])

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

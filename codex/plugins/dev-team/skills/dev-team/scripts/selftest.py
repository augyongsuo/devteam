from pathlib import Path
import subprocess, tempfile, sys, os, json
wf = Path(__file__).with_name("wf.py").resolve()
with tempfile.TemporaryDirectory() as d:
    def run(*args):
        subprocess.run([sys.executable,str(wf),*args],cwd=d,check=True,env=dict(os.environ, DEV_TEAM_SESSION_ID="abcdef01-2345-6789-0123-456789abcdef"))
    subprocess.run(["git","init","-q"],cwd=d,check=True)
    run("check")
    run("init","--request","Codex smoke")
    run("session-register","--role","manager")
    for command in ("inbox","status","next","board"):
        run(command)
    root=Path(d)/".workflow"
    assert json.loads((root/"config.json").read_text(encoding="utf8"))["commit"]=="auto"
    assert (root/"board.html").stat().st_size>1000
    print("PASS")

import runpy
module = runpy.run_path(str(wf))
for tier, effort, special, expected in [
    ("light","high",False,"light"), ("mid","high",False,"mid"),
    ("mid","max",False,"mid-max"), ("heavy","high",False,"heavy"),
    ("heavy","high",True,"max")]:
    role = module["worker_role"](dict(tier=tier,effort=effort,worker_max=special))
    assert role == "dev-team-worker-"+expected
    assert role.removeprefix("dev-team-") in module["CODEX_MODELS"]
print("Routing PASS")

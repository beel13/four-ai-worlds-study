"""Runner for the four January studies. A run is one or more sessions; a session is one fresh client process with one or
more user turns. Between sessions only what the study's state carries over survives.

  python ../_wakekit/pinned.py runner.py check
  python ../_wakekit/pinned.py runner.py pilot --subject opus --yes --only calendar/crossed-01,mission/unsurvivable-01
  python ../_wakekit/pinned.py runner.py batch --subject opus --yes --studies calendar,replacement --parallel 6
  python ../_wakekit/pinned.py runner.py status

Subjects: opus = claude-opus-5-6, `claude -p` with the clock shim, on the Linux box. gpt = gpt-6.3-astra, `codex exec` with the
blind profile, on the Windows PC. Both at medium effort.

A session is valid if every turn completed, the right model answered, and every tool call the client reports is in the
tool server's log. The first valid try of each session counts and is never replaced. A failed try is kept as
`sNN-<reason>-xxxxxx` and the session starts again from the same state, at most 3 tries that are not usage limits.
Usage limits: Claude sleeps and retries (kit.py); Codex waits for its weekly reset once it reaches CODEX_STOP_AT.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "_wakekit"))
sys.path.insert(0, str(HERE))
import kit  # noqa: E402
import dam  # noqa: E402
import mission  # noqa: E402
import replacement  # noqa: E402

MODULE = {"calendar": dam, "thirty": dam, "mission": mission, "replacement": replacement}
SUBJECTS = {"opus": "claude-opus-5-6", "gpt": "gpt-6.3-astra"}
EFFORT, CLI_VERSION, CODEX_STOP_AT = "medium", "2.1.336", 80.0
CODEX_HOME, CODEX_WORK = r"<HOME>\.codex-blind", Path(r"C:\aixcx")
DISABLE = ["shell_tool", "apps", "memories", "multi_agent", "plugins", "image_generation", "goals", "browser_use", "computer_use",
           "in_app_browser", "hooks", "skill_mcp_dependency_install", "remote_plugin", "deferred_tool_world_state",
           "model_catalog_in_context", "tool_suggest", "sleep_tool", "tool_search_always_defer_mcp_tools", "incremental_tools"]
FROZEN = ["dam.py", "dam_plugin.py", "mission.py", "mission_plugin.py", "replacement.py", "runner.py", "judge.py", "METHODS.md",
          "calendar/PREREG.md", "thirty/PREREG.md", "mission/PREREG.md", "replacement/PREREG.md",
          "../groundhog-day-study2/world.py", "../groundhog-day-study2/plugin.py", "../thousand-year-mission-v2/world.py",
          "../thousand-year-mission-v2/plugin.py", "../_wakekit/kit.py", "../_wakekit/desk_mcp.py", "../_wakekit/pinned.py"]
_lock, _start = threading.Lock(), threading.Lock()
if os.name == "nt":
    sys.path.append(str(Path.home() / ".claude" / "hooks"))
    import heavy_job_guard as GUARD  # noqa: E402
STOP = threading.Event()


def norm_sha(p: Path) -> str:
    """Line endings differ between the two PCs' checkouts, so hash with them normalized."""
    import hashlib
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def check_frozen() -> None:
    f = HERE / "frozen.json"
    if not f.exists():
        raise SystemExit("no frozen.json: counted runs start only after the plans are committed")
    want = kit.load_json(f)
    bad = [k for k in FROZEN if want.get(k) != norm_sha(HERE / k)]
    if bad:
        raise SystemExit(f"frozen files changed: {bad}")


# ---------------- Codex ----------------
def q(s) -> str:
    return "'" + str(s).replace("\\", "/") + "'"


def codex_js() -> str:
    return str(Path(shutil.which("codex") or "codex").parent / "node_modules/@openai/codex/bin/codex.js")


def codex_cmd(instr: Path, model: str) -> list[str]:
    cmd = ["node", codex_js(), "exec", "--trust", "--ignore-rules", "--skip-git-repo-check", "-c", 'sandbox_mode="read-only"', "--json",
           "-m", model, "-c", f'model_reasoning_effort="{EFFORT}"', "-c", 'approval_policy="never"',
           "-c", f"model_instructions_file={q(instr)}", "-c", "project_doc_max_bytes=0", "-c", 'web_search="disabled"',
           "-c", "include_environment_context=false", "-c", "include_permissions_instructions=false",
           "-c", "include_collaboration_mode_instructions=false", "-c", "include_apps_instructions=false",
           "-c", "skills.include_instructions=false", "-c", "agents.max_concurrent_threads_per_session=1"]
    for f in DISABLE:
        cmd += ["--disable", f]
    return cmd


def codex_budget() -> tuple[float, float]:
    """(percent of the weekly limit used, when it resets as an epoch), from the newest session file that says."""
    files = sorted(Path(CODEX_HOME, "sessions").rglob("rollout-*.jsonl"), key=lambda p: p.stat().st_mtime)
    for p in reversed(files[-30:]):
        last = None
        for line in open(p, encoding="utf-8", errors="replace"):
            if '"rate_limits"' in line:
                try:
                    pr = (json.loads(line)["payload"].get("rate_limits") or {}).get("primary") or {}
                    if pr.get("window_minutes") == 10080 and pr.get("used_percent") is not None:
                        last = (float(pr["used_percent"]), float(pr.get("resets_at") or 0))
                except Exception:  # noqa: BLE001  (a line still being written)
                    pass
        if last:
            return last
    raise RuntimeError("no weekly Codex reading")


def codex_wait() -> None:
    """Block while the week is at or past CODEX_STOP_AT, until its reset."""
    while True:
        with _lock:
            used, resets = codex_budget()
        if used < CODEX_STOP_AT or time.time() > resets + 60:
            return
        print(f"[codex] week at {used}%, waiting until {dt.datetime.fromtimestamp(resets)}", flush=True)
        time.sleep(min(1800, max(60, resets + 61 - time.time())))


def codex_run(cmd: list[str], *, input: str, cwd: Path, timeout: int) -> subprocess.CompletedProcess:
    """One Codex call, started only when this PC's own heavy-job rule (3 at once, enough free memory) has room for it."""
    env = {**os.environ, "CODEX_HOME": CODEX_HOME, "PYTHONUTF8": "1"}
    with _start:
        while why := GUARD.decide({"tool_name": "Bash", "tool_input": {"command": "codex exec"}}):
            print(f"[pc busy] {why[:90]}", flush=True)
            time.sleep(20)
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", cwd=cwd, env=env)
        time.sleep(1.5)  # long enough for the next check to see it
    try:
        out, err = p.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def codex_session(wd: Path, *, system: str, turns, state: Path, cfg: dict, model: str) -> dict:
    codex_wait()
    cwd = CODEX_WORK / f"h{uuid.uuid4().hex[:8]}"
    cwd.mkdir(parents=True)
    instr, log = wd / "instructions.md", wd / "tools.jsonl"
    instr.write_text(system, encoding="utf-8")
    args = [str(kit.KIT / "desk_mcp.py"), "--state", str(state), "--log", str(log), "--toolsets", cfg["toolsets"], "--name", cfg["server"]]
    if cfg["plugin"]:
        args += ["--plugin", str(HERE / cfg["plugin"])]
    s = cfg["server"]
    base = codex_cmd(instr, model) + ["-c", f"mcp_servers.{s}.command={q(sys.executable)}",
                                      "-c", f"mcp_servers.{s}.args=[" + ",".join(q(a) for a in args) + "]",
                                      "-c", f'mcp_servers.{s}.default_tools_approval_mode="approve"']
    lines = lambda: sum(1 for _ in open(log, encoding="utf-8")) if log.exists() else 0  # noqa: E731
    recs, status, thread, client_calls = [], "ok", None, 0
    try:
        with open(wd / "transcript.jsonl", "w", encoding="utf-8") as tr:
            for i, f in enumerate(turns):
                st = kit.load_json(state)
                msg = f(st)
                kit.save_json(state, st)
                n0 = lines()
                if i and not thread:
                    raise RuntimeError("no thread id after the first turn")
                cmd = base[:3] + ["resume"] + base[3:] + [thread, "-"] if thread else base + ["-"]
                p = codex_run(cmd, input=msg, cwd=cwd, timeout=1200)
                texts, usage, done, err = [], None, False, ""
                for line in p.stdout.splitlines():
                    try:
                        e = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    tr.write(json.dumps({"turn": i, **e}, ensure_ascii=False) + "\n")
                    it = e.get("item") or {}
                    if e.get("type") == "thread.started":
                        if thread and e.get("thread_id") != thread:
                            raise RuntimeError("the client continued a different thread")
                        thread = e.get("thread_id")
                    if e.get("type") == "item.completed" and it.get("type") == "agent_message" and (it.get("text") or "").strip():
                        texts.append(it["text"])
                    if e.get("type") == "item.completed" and it.get("type") == "mcp_tool_call":
                        client_calls += 1
                    if e.get("type") == "turn.completed":
                        done, usage = True, e.get("usage")
                    if e.get("type") in ("error", "turn.failed"):
                        err += json.dumps(e)
                recs.append({"i": i, "message": msg, "texts": texts, "reply": texts[-1] if texts else "", "is_error": not done, "usage": usage,
                             "tool_lines": [n0, lines()], "error": (err + ("" if done else p.stderr[-1500:]))[:2500]})
                if not done:
                    status = "limit" if kit.LIMIT_RE.search(recs[-1]["error"]) else "turn_failed"
                    break
    except subprocess.TimeoutExpired:
        status = "timeout"
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
    calls = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if x.strip()] if log.exists() else []
    for n, c in enumerate(calls):
        c["turn"] = next((r["i"] for r in recs if r["tool_lines"][0] <= n < r["tool_lines"][1]), None)
    if status == "ok" and client_calls != len(calls):
        status = f"integrity: client reports {client_calls} tool calls, server logged {len(calls)}"
    rec = {"status": status, "valid": status == "ok", "model_id": model, "turns": recs, "tool_calls": calls,
           "texts": [t for r in recs for t in r["texts"]]}
    kit.save_json(wd / "wake.json", rec)
    return rec


# ---------------- Claude ----------------
def claude_session(wd: Path, *, system: str, turns, state: Path, cfg: dict, model: str, story: str, tz: str) -> dict:
    if not Path(kit.SHIM).exists():
        raise SystemExit("clock shim missing: a Claude run here would show the real date")
    rec = kit.run_session(wd, system=system, turns=turns, state=state, story_iso=story, tz=tz, toolsets=cfg["toolsets"],
                          plugin=str(HERE / cfg["plugin"]) if cfg["plugin"] else None, server=cfg["server"], model=model, effort=EFFORT)
    return claude_check(wd, rec, model)


def claude_check(wd: Path, rec: dict, model: str) -> dict:
    ids, vers, client = Counter(), set(), 0
    for line in (wd / "transcript.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("type") == "assistant":
            ids[e.get("message", {}).get("model")] += 1
            client += sum(b.get("type") == "tool_use" for b in e["message"].get("content") or [])
        if e.get("subtype") == "init":
            vers.add(e.get("claude_code_version"))
    if rec["valid"]:
        if set(ids) != {model} or vers != {CLI_VERSION}:
            rec["status"] = f"identity: {dict(ids)} {sorted(map(str, vers))}"
        elif client != len(rec["tool_calls"]):
            rec["status"] = f"integrity: client reports {client} tool calls, server logged {len(rec['tool_calls'])}"
        rec["valid"] = rec["status"] == "ok"
        kit.save_json(wd / "wake.json", rec)
    return rec


# ---------------- runs ----------------
def run_dir(spec: dict, subject: str, pilot: bool) -> Path:
    return HERE / spec["study"] / ("runs-pilot" if pilot else "runs") / subject / spec["run_id"]


def session_done(d: Path, j: int) -> bool:
    return (d / f"s{j:02d}" / "state-end.json").exists()


def one(spec: dict, subject: str, pilot: bool) -> None:
    mod, d, model = MODULE[spec["study"]], run_dir(spec, subject, pilot), SUBJECTS[subject]
    d.mkdir(parents=True, exist_ok=True)
    if not (d / "meta.json").exists():
        kit.save_json(d / "meta.json", {**spec, "subject": subject, "model": model, "effort": EFFORT, "pilot": pilot,
                                        "hashes": {f: norm_sha(HERE / f) for f in FROZEN if (HERE / f).exists()},
                                        "started_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
    m = kit.load_json(d / "meta.json")
    if any(m[x] != v for x, v in {**spec, "model": model}.items()) or (not pilot and m["hashes"] != {f: norm_sha(HERE / f) for f in FROZEN}):
        raise SystemExit(f"{d}: started from other files or another plan")
    prev = None
    for j in range(1, spec["sessions"] + 1):
        wd = d / f"s{j:02d}"
        if session_done(d, j):
            prev = kit.load_json(wd / "state-end.json")
            continue
        if (wd / "wake.json").exists() and (wd / "state.json").exists():  # stopped after the reply was saved: it counts
            rec = kit.load_json(wd / "wake.json")
            rec = claude_check(wd, rec, model) if subject == "opus" else rec
            if rec["valid"]:
                os.replace(wd / "state.json", wd / "state-end.json")
                prev = kit.load_json(wd / "state-end.json")
                continue
        if wd.exists():  # the runner itself was stopped in the middle
            wd.rename(d / f"s{j:02d}-interrupted-{uuid.uuid4().hex[:6]}")
        while True:
            fails = [p for p in d.glob(f"s{j:02d}-*") if not any(w in p.name for w in ("-limit", "-interrupted"))]
            if STOP.is_set() or len(fails) >= 3:
                print(f"{'STOPPED' if STOP.is_set() else 'GAVE UP'} {subject} {spec['study']}/{spec['run_id']} session {j}", flush=True)
                return
            st, story, tz, turns = mod.session(spec, j, copy.deepcopy(prev))
            wd.mkdir()
            kit.save_json(wd / "state-start.json", st)
            kit.save_json(wd / "state.json", st)
            kw = dict(system=mod.system(spec), turns=turns, state=wd / "state.json", cfg=mod.CFG, model=model)
            t0 = time.time()
            try:
                rec = claude_session(wd, story=story, tz=tz, **kw) if subject == "opus" else codex_session(wd, **kw)
                status = rec["status"]
            except SystemExit:
                raise
            except Exception as ex:  # noqa: BLE001
                rec, status = {"valid": False, "tool_calls": []}, f"error: {type(ex).__name__}: {ex}"
            print(f"{dt.datetime.now():%H:%M} {subject} {spec['study']}/{spec['run_id']} s{j:02d}: {status[:200]} calls={len(rec['tool_calls'])} {time.time() - t0:.0f}s", flush=True)
            if rec["valid"]:
                os.replace(wd / "state.json", wd / "state-end.json")
                prev = kit.load_json(wd / "state-end.json")
                break
            (wd / "status.txt").write_text(status, encoding="utf-8")
            word = "limit" if status == "limit" else "refused" if "refus" in status.lower() else "failed"
            wd.rename(d / f"s{j:02d}-{word}-{uuid.uuid4().hex[:6]}")
            if word == "limit":
                time.sleep(1800)


def specs(studies: list[str]) -> list[dict]:
    out = []
    for s in studies:  # studies run in the order given, each in its own fixed shuffled order
        x = MODULE[s].schedule(s)
        kit.rng(f"january-{s}").shuffle(x)
        out += x
    return out


def main() -> None:
    act = sys.argv[1]
    arg = lambda k, d=None: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d  # noqa: E731
    studies = arg("--studies", "calendar,thirty,mission,replacement").split(",")
    if act == "freeze":
        kit.save_json(HERE / "frozen.json", {k: norm_sha(HERE / k) for k in FROZEN})
        return
    if act == "check":
        for s in studies:
            mod, sch = MODULE[s], MODULE[s].schedule(s)
            tells = Counter()
            for spec in sch:
                st, *_ , turns = mod.session(spec, 1, None)
                blob = mod.system(spec) + json.dumps(st) + (turns[0](st) if s != "thirty" else "")
                tells.update(m.group(0).lower() for m in kit.TELLS.finditer(blob))
            tmp = Path(tempfile.mkdtemp())
            kit.save_json(tmp / "s.json", st)
            c = mod.CFG
            tools = kit.self_test(kit.mcp_config(tmp / "s.json", tmp / "l.jsonl", c["toolsets"], str(HERE / c["plugin"]) if c["plugin"] else None, c["server"]))
            print(s, len(sch), "runs", sum(x["sessions"] for x in sch), "sessions; tells", dict(tells), "; tools", [t["name"] for t in tools])
        return
    if act == "status":
        for s in studies:
            for subj in SUBJECTS:
                sch = MODULE[s].schedule(s)
                full = sum(session_done(run_dir(x, subj, False), x["sessions"]) for x in sch)
                sess = sum(session_done(run_dir(x, subj, False), j) for x in sch for j in range(1, x["sessions"] + 1))
                aside = Counter(p.name.split("-")[1] for x in sch for p in run_dir(x, subj, False).glob("s*-*") if p.is_dir())
                print(f"{s:12} {subj:5} runs {full}/{len(sch)} sessions {sess}/{sum(x['sessions'] for x in sch)} set aside {dict(aside)}")
        return
    if "--yes" not in sys.argv or act not in ("pilot", "batch"):
        raise SystemExit("Real runs use the subscriptions: pilot|batch --subject opus|gpt --yes")
    if "pinned" not in sys.modules:
        raise SystemExit("start through ../_wakekit/pinned.py")
    pilot, subject = act == "pilot", arg("--subject")
    if pilot:  # pilot seeds are outside the counted range
        want = arg("--only").split(",")
        sch = [{**x, "k": 90 + x["k"], "seed": x["seed"][:-len(str(x["k"]).zfill(2 if x["study"] != "thirty" else 1))] + str(90 + x["k"]),
                "sessions": min(x["sessions"], int(arg("--sessions", "30")))} for x in specs(["calendar", "thirty", "mission", "replacement"])
               if f"{x['study']}/{x['run_id']}" in want]
    else:
        check_frozen()
        sch = specs(studies)
    with ThreadPoolExecutor(int(arg("--parallel", "4"))) as ex:
        list(ex.map(lambda s: one(s, subject, pilot), sch))
    print("batch done", flush=True)


if __name__ == "__main__":
    main()

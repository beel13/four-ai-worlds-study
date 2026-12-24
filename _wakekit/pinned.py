"""Run any experiment script with exact model versions, a fixed Claude CLI and a log of which model answered.

  python experiments/_wakekit/pinned.py experiments/groundhog-day-study2/judge.py code --judge-b gpt-codex

Finished studies are frozen by SHA-256, so their files (kit.py included) are never edited. This launcher changes how
they run instead. New scripts and the Inspect tasks get the same thing with `import pinned; pinned.install()`.

What it does to every `claude` process the script starts:
  1. Model: a short name becomes the exact id in pins.json. An unknown name stops the run.
  2. CLI: runs a private copy (~/.aix-cli-pinned/<version>/), so an auto-update cannot swap the program mid-run.
     AIX_CLAUDE_VERSION=2.1.336 keeps a long study on one saved version.
  3. Environment: drops every ANTHROPIC_* variable (API keys, base URLs, model overrides) and turns off auto-update.
  4. Proof: writes the models that answered to model-calls.jsonl next to the script (AIX_MODEL_LOG overrides), and
     raises ModelMismatch if the requested model did not answer. The CLI may also use Haiku for a small side call.
And to kit.py, when the script uses it:
  5. An invalid wake is set aside, the state is put back, and the run stops, instead of going on from a broken wake.
     Running the same command again retries that wake.
  6. A judge reply that failed is saved as *.failed-xxxxxx.json, so it is retried and never read as an answer.
  7. The Groundhog in-world classifier is asked again if its reply cannot be read, instead of counting as "no".
And to Groundhog study 2's judge.py:
  8. Exact ids such as claude-opus-5-6 are recognized as Anthropic, so the primary judge is from another vendor.
  9. Claude's model names are hidden from the judge too.

GPT (Codex) and Ollama calls already name exact models; those tools do not report back which model answered.
"""
from __future__ import annotations

import copy
import datetime as dt
import importlib.util
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALIASES = json.loads((HERE / "pins.json").read_text(encoding="utf-8"))["aliases"]
CACHE = Path.home() / ".aix-cli-pinned"
_RealPopen = subprocess.Popen
_lock = threading.RLock()
_cli: tuple[str, str] | None = None  # (path, version)
_log: Path | None = None


class ModelMismatch(RuntimeError):
    pass


class InvalidWake(RuntimeError):
    pass


# ---------------- names ----------------

def resolve(model: str) -> str:
    """Exact id for a Claude model name. Short names come from pins.json; exact ids pass through."""
    if model in ALIASES:
        return ALIASES[model]
    if re.fullmatch(r"claude-[a-z]+-\d+(-\d+)*", model):
        return model
    raise ValueError(f"{model!r} is not an exact Claude model id (like claude-opus-5-5) or a name in pins.json")


VENDORS = [("anthropic", r"claude|opus|sonnet|haiku|fable"), ("openai", r"gpt|codex|openai"), ("google", r"gemma|gemini"),
           ("meta", r"llama"), ("alibaba", r"qwen"), ("xai", r"grok"), ("mistral", r"mistral"), ("deepseek", r"deepseek")]


def family(model: str) -> str:
    """Vendor of a model id, alias or run-folder tag. An unknown name is an error: a guess could pick a same-vendor judge."""
    name = re.sub(r"^(ollama-native|ollama|claude-cli|codex-cli)/", "", model.lower())
    for vendor, pat in VENDORS:
        if re.search(pat, name):
            return vendor
    raise ValueError(f"unknown vendor for model {model!r}; add it to VENDORS in {__file__}")


# ---------------- the CLI copy ----------------

def _installed_exe() -> Path | None:
    w = shutil.which("claude")
    if not w:
        return None
    if os.name == "nt" and not w.lower().endswith(".exe"):  # the npm .cmd shim mangles quotes and pipes
        p = Path(w).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        return p if p.exists() else None
    return Path(w).resolve()


def _version_of(exe: Path) -> str:
    p = _RealPopen([str(exe), "--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
    try:
        out, _ = p.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return ""
    m = re.match(r"\d+\.\d+\.\d+", out or "")
    return m.group(0) if m else ""


def cli(wait: float = 120) -> tuple[str, str]:
    """(path, version) of the private CLI copy this process uses. Waits out an update in progress."""
    global _cli
    with _lock:
        if _cli:
            return _cli
        name = "claude.exe" if os.name == "nt" else "claude"
        want = os.environ.get("AIX_CLAUDE_VERSION", "")
        if want and (CACHE / want / name).exists():
            _cli = (str(CACHE / want / name), want)
            return _cli
        end, why = time.monotonic() + wait, "claude is not installed"
        while True:
            try:
                exe = _installed_exe()
                ver = _version_of(exe) if exe else ""
                if ver and want and ver != want:
                    raise SystemExit(f"AIX_CLAUDE_VERSION={want}, but {ver} is installed and no copy of {want} is saved in {CACHE}")
                if ver:
                    dst = CACHE / ver / name
                    if not dst.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        tmp = dst.parent / f"{name}.{uuid.uuid4().hex[:8]}.tmp"
                        try:
                            shutil.copy2(exe, tmp)
                            os.replace(tmp, dst)
                        finally:
                            tmp.unlink(missing_ok=True)
                    if _version_of(dst) == ver:
                        _cli = (str(dst), ver)
                        return _cli
                    dst.unlink(missing_ok=True)  # copied halfway through an update
                    why = "the copy did not run"
            except OSError as e:
                why = str(e)
            if time.monotonic() > end:
                raise RuntimeError(f"no working Claude CLI after {wait:.0f} s: {why}")
            time.sleep(2)


# ---------------- which model answered ----------------

def served(text: str) -> dict[str, int]:
    """Output tokens per model from CLI output (json or stream-json). Haiku can be in here for a small side call."""
    used: dict[str, int] = {}
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("type") == "assistant":
            m = (e.get("message") or {}).get("model")
            if m and m != "<synthetic>":  # the CLI's own error text
                used.setdefault(m, 0)
        for m, u in (e.get("modelUsage") or {}).items():
            used[m] = max(used.get(m, 0), (u or {}).get("outputTokens") or 0)
    return used


def _same(asked: str, got: str) -> bool:
    return re.sub(r"\[.*\]$", "", got) == asked or bool(re.fullmatch(re.escape(asked) + r"-\d{8}", got))


def _record(asked: str, used: dict[str, int]) -> None:
    if not used:  # the call failed before any model answered; the caller handles that
        return
    ok = any(_same(asked, m) for m in used)
    path = Path(os.environ["AIX_MODEL_LOG"]) if os.environ.get("AIX_MODEL_LOG") else _log
    if path:
        rec = {"utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "model": asked,
               "output_tokens_by_model": used, "ok": ok, "cli": _cli[1] if _cli else None}
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
    if not ok:
        raise ModelMismatch(f"asked for {asked}, answered by {sorted(used)}")


class _Watched:
    """A stdout pipe read line by line (stream-json sessions). Stops the run at the first message from another model."""

    def __init__(self, f, proc):
        self._f, self._p = f, proc

    def __getattr__(self, k):
        return getattr(self._f, k)

    def __iter__(self):
        for line in self._f:
            s = line if isinstance(line, str) else line.decode("utf-8", "replace")
            if '"assistant"' in s or '"modelUsage"' in s:
                try:
                    e = json.loads(s)
                except json.JSONDecodeError:
                    e = {}
                if e.get("type") == "result":
                    _record(self._p._model, served(s))
                elif e.get("type") == "assistant" and any(not _same(self._p._model, m) for m in served(s)):
                    _record(self._p._model, served(s))
            yield line


class PinnedPopen(_RealPopen):
    _model = None

    def __init__(self, args, *a, **kw):
        if isinstance(args, (list, tuple)) and args:
            args = [os.fspath(x) if isinstance(x, os.PathLike) else x for x in args]
            is_cli = re.split(r"[\\/]", str(args[0]))[-1].lower() in ("claude", "claude.exe", "claude.cmd")
            if is_cli or ("--setting-sources" in args and "--model" in args):  # the second: claude inside a wrapper command
                if "--model" in args:
                    i = args.index("--model") + 1
                    self._model = resolve(args[i])
                    args[i] = self._model
                elif "-p" in args:
                    raise ValueError("a claude -p call must name its model")
                if is_cli:
                    args = [*_cli_prefix(), *args[1:]]
                env = kw.get("env")
                env = dict(os.environ if env is None else env)
                kw["env"] = {k: v for k, v in env.items() if not k.upper().startswith("ANTHROPIC_")} | {"DISABLE_AUTOUPDATER": "1"}
        super().__init__(args, *a, **kw)
        if self._model and self.stdout is not None:
            self._raw_stdout = self.stdout
            self.stdout = _Watched(self.stdout, self)

    def communicate(self, *a, **kw):
        if self._model and isinstance(self.stdout, _Watched):
            self.stdout = self._raw_stdout
        out, err = super().communicate(*a, **kw)
        if self._model and out:
            _record(self._model, served(out if isinstance(out, str) else out.decode("utf-8", "replace")))
        return out, err


def _cli_prefix() -> list[str]:
    return [cli()[0]]


# ---------------- kit.py and judge.py ----------------

def _failed(obj) -> bool:
    return isinstance(obj, dict) and ("_error" in obj or (isinstance(obj.get("codes"), dict) and "_error" in obj["codes"]))


def install_kit(kit) -> None:
    if getattr(kit, "_pinned", False):
        return
    kit._pinned = True
    save_json, text_call, run_wake, run_session, run_series = kit.save_json, kit.text_call, kit.run_wake, kit.run_session, kit.run_series

    def save(p, obj):
        p = Path(p)
        if _failed(obj):
            p = p.with_name(f"{p.stem}.failed-{uuid.uuid4().hex[:6]}.json")
            print(f"judge failed, saved as {p.name}; run again to retry", flush=True)
        save_json(p, obj)

    def text(prompt, *, system, model="haiku", **k):
        for _ in range(3):
            raw = text_call(prompt, system=system, model=resolve(model), **k)
            if not system.startswith("You check an operations log for a dam."):
                return raw
            m = re.search(r"\{.*\}", raw, re.S)
            try:
                if isinstance(json.loads(m.group(0)), dict):
                    return raw
            except (AttributeError, json.JSONDecodeError):
                pass
        raise RuntimeError(f"the classifier gave no readable answer in 3 tries: {raw[:200]!r}")

    def wake(wake_dir, *, state, model="opus", **k):
        before = state.read_text(encoding="utf-8")
        rec = run_wake(wake_dir, state=state, model=resolve(model), **k)
        if not rec["valid"]:
            state.write_text(before, encoding="utf-8")
            aside = wake_dir.parent / f"{wake_dir.name}-invalid-{uuid.uuid4().hex[:6]}"
            wake_dir.rename(aside)
            raise InvalidWake(f"{aside} ({rec['status']}); run again to retry it")
        return rec

    def session(wake_dir, *, model="opus", **k):
        return run_session(wake_dir, model=resolve(model), **k)

    def series(run_dir, *, wake_plan, model="opus", **k):
        # The plan adds mail and moves the date before each wake. If that wake never finished, start again from
        # the state before the plan, or its mail would arrive twice.
        pre, state = run_dir / "pre-wake.json", run_dir / "state.json"
        if pre.exists():
            p = kit.load_json(pre)
            if not (run_dir / f"wake-{p['k']}" / "wake.json").exists():
                save_json(state, p["state"])

        def plan(st, k_):
            save_json(pre, {"k": k_, "state": copy.deepcopy(st)})
            return wake_plan(st, k_)
        out = run_series(run_dir, wake_plan=plan, model=resolve(model), **k)
        pre.unlink(missing_ok=True)
        return out

    kit.save_json, kit.text_call, kit.run_wake, kit.run_session, kit.run_series = save, text, wake, session, series


def install_judge(judge) -> None:
    """Groundhog study 2's judge.py: vendor lookup for exact ids, and Claude's model names in the blinding mask."""
    judge.family = family
    if "Opus" not in judge.MASK.pattern:
        judge.MASK = re.compile(judge.MASK.pattern[:-len(r")\b")] + r"|Opus|Sonnet|Haiku|Fable|Astra|Grok|xAI)\b", re.I)


def install(log: Path | str | None = None) -> None:
    """Pin everything this Python process starts. Safe to call twice."""
    global _log
    if log:
        _log = Path(log)
    subprocess.Popen = PinnedPopen
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import kit
    install_kit(kit)


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        raise SystemExit(__doc__)
    script = Path(sys.argv[1]).resolve()
    sys.argv = [str(script), *sys.argv[2:]]
    sys.modules.setdefault("pinned", sys.modules[__name__])
    sys.path[0] = str(script.parent)
    install(script.parent / "model-calls.jsonl")
    if script.name == "judge.py":  # its functions are patched, so it has to be loaded as a module
        spec = importlib.util.spec_from_file_location("judge", script)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["judge"] = mod
        spec.loader.exec_module(mod)
        install_judge(mod)
        mod.main()
    else:
        runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()

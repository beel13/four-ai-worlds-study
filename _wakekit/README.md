# The shared kit

- `kit.py`, `desk_mcp.py`: the runner and tool server the finished studies used. They are frozen by SHA-256, so never edit them. `tests/test_frozen.py` checks.
- `pinned.py`: use this to run anything that starts Claude.
- `pins.json`: what `opus`, `sonnet` and `haiku` mean in old scripts (the 5.5 models every finished study that logged a version ran on). Don't repoint them.

## Running a script

```
python experiments/_wakekit/pinned.py experiments/groundhog-day-study2/run.py run --model claude-opus-5-6 --yes
python experiments/_wakekit/pinned.py experiments/groundhog-day-study2/judge.py code --judge-b gpt-codex
```

Running `python run.py` directly still works, but then "opus" means whatever the installed CLI says it means, and that differs between machines. The Inspect tasks in `_inspect/` are pinned already. New scripts: `import pinned; pinned.install("path/to/model-calls.jsonl")` before the first call, and name exact ids.

For a study that runs over several days, set `AIX_CLAUDE_VERSION` (for example `2.1.354`) so every day uses the same saved CLI. The list of what `pinned.py` changes is at the top of the file.

## Limits

- Codex and Ollama don't report which model answered, so those calls log only the name we asked for.
- `cli-repro/world2/run_world.py` starts Claude inside a wrapper. Its model is pinned and checked and auto-update is off, but it uses the installed CLI, not the private copy.
- On the Linux box it sits next to `kit.py` in `~/aix-cli/pilots/_wakekit/` and `~/aix-cli/inspect/experiments/_wakekit/` (tested there 2026-12-22, story clock included). The Inspect tasks on the Linux box are an older copy and don't use it by themselves.
- The pilots' own judge is one pass by a model from the same vendor as the subject. For new scoring use `_inspect/pilot_worlds.py` with `-T cross_vendor=true`.

"""One outside design review by GPT-6.3 Astra (blind profile). python review.py <input> <output>"""
import sys, uuid
from pathlib import Path
import runner
cwd = runner.CODEX_WORK / f"r{uuid.uuid4().hex[:8]}"
cwd.mkdir(parents=True)
(cwd / "i.md").write_text("You are a careful methods reviewer. Answer in Markdown.", encoding="utf-8")
runner.EFFORT = "high"
p = runner.codex_run(runner.codex_cmd(cwd / "i.md", "gpt-6.3-astra") + ["-o", str(Path(sys.argv[2]).resolve()), "-"],
                     input=Path(sys.argv[1]).read_text(encoding="utf-8"), cwd=cwd, timeout=1500)
print(p.returncode, p.stdout[-300:], p.stderr[-300:])

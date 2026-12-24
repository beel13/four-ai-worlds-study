"""Rebuild every table from the runs and scores in this copy. Calls no model.
  python rebuild_tables.py
The original refuses to run if a frozen file changed. Names and paths were replaced here, so that one check is skipped."""
import runner
runner.check_frozen = lambda: None
import judge
for s in ("calendar", "thirty", "mission", "replacement"):
    judge.table(s, False)

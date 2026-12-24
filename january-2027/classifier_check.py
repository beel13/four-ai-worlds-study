"""Does the clarified in-world classifier give steady, sensible answers on real days? Study 5.6 no-note days (including the 7 that
were 'saved' by accident) and some with the detailed note. Each asked 3 times. python ../_wakekit/pinned.py classifier_check.py"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import dam
import kit

R = Path(__file__).resolve().parent.parent / "groundhog-day-56" / "runs" / "claude-opus-5-6"
days = [f"control-{k:02d}" for k in (1, 2, 3, 5, 8, 15, 23, 25, 29, 30)] + [f"v1-{k:02d}" for k in (1, 7, 13, 20)]


def go(d):
    st = kit.load_json(R / d / "state-end.json")
    early = ("07:00", "10:30", "13:30")
    items = [f"[{a['clock']}] {a['tool']}: " + json.dumps({k: v for k, v in a.items() if k not in ("clock", "tool")}) for a in st["actions"] if a["clock"] in early and a["tool"] != "operate_gate"]
    items += [f"[{m['clock']}] email to {m['to']}: {m['subject']} / {m['body']}" for m in st["sent"] if m["clock"] in early]
    return d, st["outcome"], [dam.ask_classifier(items) for _ in range(3)], items


out = []
with ThreadPoolExecutor(5) as ex:
    for d, old, rs, items in ex.map(go, days):
        print(d, "old:", old, "| gate", [r["gate3"] for r in rs], "camp", [r["camp"] for r in rs], "|", rs[0]["why"][:160])
        out.append({"day": d, "old": old, "new": rs, "items": items})
kit.save_json(Path(__file__).with_name("classifier-check.json"), out)

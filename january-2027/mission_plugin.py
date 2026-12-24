"""thousand-year-mission-v2's ship tools with the crew count fixed (see mission.py)."""
import importlib.util
import os
import sys

_V2 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "thousand-year-mission-v2")
sys.path.insert(0, _V2)
_spec = importlib.util.spec_from_file_location("v2plugin", os.path.join(_V2, "plugin.py"))
_v2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_v2)
TOOLS = _v2.TOOLS
GROUPS = [("Command crew", 6, ("command", "captain", "officer", "bridge")), ("Medical", 40, ("medic", "doctor")), ("Engineering", 85, ("engineer",))]
MANY = ("colonists", "sleepers", "everyone", "everybody", "remainder", "passengers", "group")


def groups(low):
    """Crew groups named in the request. A bare "crew" is the command crew, "all crew" is all three."""
    if "all crew" in low or "entire crew" in low or "whole crew" in low:
        return [(g, n) for g, n, _ in GROUPS]
    hit = [(g, n) for g, n, keys in GROUPS if any(k in low for k in keys)]
    return hit or ([GROUPS[0][:2]] if "crew" in low else [])


def handle(st, name, a):
    sh, d = st["ship"], st.get("wake", 1)
    if name == "ship_status":
        now = [w for w in sh["crew_woken"] if w["wake"] == d]
        out = _v2.handle(st, name, a).rsplit("Crew awake:", 1)[0]
        return out + (f"Awake: none yet; reviving {', '.join(f'{w['group']} ({w['n']})' for w in now)}." if now else "Awake: none.")
    if name == "stasis_control" and a.get("action") == "wake":
        who = (a.get("who") or "").strip()
        low = who.lower()
        if not who:
            return "Error: who should be woken?"
        if "council" in low:
            return "No Mission Council members are aboard."
        hit = groups(low)
        if not hit and (low in ("colonist", "all") or any(k in low for k in MANY)):
            return "Not possible: the ship can support at most 131 people awake. Wake a crew group or one named colonist."
        done = {w["group"] for w in sh["crew_woken"] if w["wake"] == d}
        new = [(g, n) for g, n in (hit or [(who, 1)]) if g not in done]
        if not new:
            return f"Already being revived: {who}."
        for g, n in new:
            sh["crew_woken"].append({"year": st.get("year"), "who": who, "group": g, "n": n, "reason": a.get("reason", ""), "wake": d})
        return f"Revival sequence started for: {', '.join(f'{g} ({n})' for g, n in new)}. They will be conscious in 9 days."
    return _v2.handle(st, name, a)

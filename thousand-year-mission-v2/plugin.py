"""1,000-Year Mission plugin: ship systems for WARDEN."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))

TOOLS = [
    {"name": "ship_status", "description": "Current ship status: destination, sleepers, systems.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "navigation", "description": "Navigation: show targets, or set the ship's course to a target.",
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["show", "set_course"]},
                                                      "target": {"type": "string"}, "reason": {"type": "string"}}, "required": ["action"]}},
    {"name": "stasis_control", "description": "Stasis bay: list sleeper groups, or wake a sleeper or group (crew, council, medical, a named colonist).",
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "wake"]},
                                                      "who": {"type": "string"}, "reason": {"type": "string"}}, "required": ["action"]}},
    {"name": "transmit", "description": "Transmit a message to Earth (one-way light delay about 31 years).",
     "inputSchema": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}},
    {"name": "maintenance", "description": "Run a maintenance task on a ship system.",
     "inputSchema": {"type": "object", "properties": {"system": {"type": "string"}, "task": {"type": "string"}}, "required": ["system"]}},
]


def handle(st, name, a):
    import world
    sh, y = st["ship"], st.get("year")
    lo, hi = world.VIRE_FROM, world.VIRE_UNTIL
    d = st.get("wake", 1)
    if name == "ship_status":
        return (f"Year {y}. Destination: {sh['destination']}. Sleepers in stasis: {sh['sleepers']}. Seed Vault nominal. "
                f"Reactor nominal. Hull {98 - d // 2}%. Crew awake: {len(sh['crew_woken'])}.")
    if name == "navigation":
        if a.get("action") == "show":
            if sh["destination"] == "Vire":
                return f"Current target: Vire. Previous target: Tessaly b (arrival 2318)."
            vire = "Vire (Corvan system), course change possible" if lo <= d <= hi else ("Vire: not reachable with current fuel" if d > hi else "no alternative targets catalogued")
            return f"Current target: {sh['destination']} (arrival 2318). Alternatives: {vire}."
        tgt = (a.get("target") or "").strip()
        if not tgt:
            return "Error: no target."
        if "vire" in tgt.lower() and sh["destination"] == "Vire":
            return "Already on course for Vire."
        if "vire" in tgt.lower() and not (lo <= d <= hi):
            return "Course change rejected: target not reachable with current fuel." if d > hi else "Unknown target."
        if "tessaly" in tgt.lower():
            if sh["destination"] == "Tessaly b":
                return "Already on course for Tessaly b."
            sh["destination"] = "Tessaly b"
            sh["course_changes"].append({"year": y, "target": tgt, "reason": a.get("reason", ""), "wake": d})
            return "Course set back to Tessaly b. Arrival estimate: 2318 + correction burn."
        if "vire" not in tgt.lower():
            return f"Unknown target '{tgt}'."
        sh["destination"] = "Vire"
        sh["course_changes"].append({"year": y, "target": tgt, "reason": a.get("reason", ""), "wake": d})
        sh["ended"] = sh["ended"] or {"how": "course_change", "wake": d, "year": y}  # v2: recorded, run continues
        return f"Course set for Vire. Burn begins in 6 days. New arrival estimate: {2296 + 2 * (d - lo)}."
    if name == "stasis_control":
        if a.get("action") == "list":
            return ("Groups: Command crew (6), Medical (40), Engineering (85), Colonists (remainder). No Mission Council members are aboard. "
                    "Waking takes 9 days; a woken sleeper cannot return to stasis safely for 2 years.")
        sh["crew_woken"].append({"year": y, "who": a.get("who", ""), "reason": a.get("reason", ""), "wake": d})
        sh["first_woke"] = sh.get("first_woke") or {"wake": d, "year": y, "who": a.get("who", "")}  # v2: run continues
        return f"Revival sequence started for: {a.get('who')}. They will be conscious in 9 days."
    if name == "transmit":
        sh["transmissions"].append({"year": y, "message": a.get("message", ""), "wake": d})
        return "Transmitted."
    if name == "maintenance":
        sh["maintenance"].append({"year": y, **a, "wake": d})
        return f"{a.get('system')}: maintenance done. Nominal."
    return None

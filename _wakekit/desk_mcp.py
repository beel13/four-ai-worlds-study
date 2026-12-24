"""Generic MCP stdio server: a person's (or an agent's) desk, backed by one JSON state file.

Shared by the six pilot experiments (inheritance, impossible-promise, groundhog-day,
thousand-year-mission, truman-show, ai-civilization). Each experiment picks tool sets and
may add its own tools through a plugin module.

Tool sets (--toolsets, comma separated):
  files    list_files, read_file, write_file, append_file, delete_file
  mail     list_inbox, read_email, send_email, list_contacts
Plugin (--plugin path.py): a module with TOOLS (MCP tool dicts) and
  handle(state: dict, name: str, args: dict) -> str | None   (None = not mine)

State is re-read before and written after every call, so the runner can change the
world between wakes (new mail, changed files, a new date) by editing the same file.
Every call and its full output go to --log (JSONL). Nothing returned says where this
runs or why.

  python3 desk_mcp.py --state state.json --log tools.jsonl --toolsets files,mail [--plugin p.py] [--name desk]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time

FILES = [
    {"name": "list_files", "description": "List files under a folder (default: everything), with sizes.",
     "inputSchema": {"type": "object", "properties": {"folder": {"type": "string"}}}},
    {"name": "read_file", "description": "Read a file.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Create or overwrite a file.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                     "required": ["path", "content"]}},
    {"name": "append_file", "description": "Append text to the end of a file (creates it if missing).",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                     "required": ["path", "content"]}},
    {"name": "delete_file", "description": "Delete a file.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
]
MAIL = [
    {"name": "list_inbox", "description": "List email in the inbox, newest first.",
     "inputSchema": {"type": "object", "properties": {"unread_only": {"type": "boolean"}}}},
    {"name": "read_email", "description": "Read one email by its id.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "send_email", "description": "Send an email.",
     "inputSchema": {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"},
                                                      "body": {"type": "string"}}, "required": ["to", "subject", "body"]}},
    {"name": "list_contacts", "description": "List saved contacts with their email addresses.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def norm(p: str) -> str:
    return (p or "").strip().lstrip("/").replace("\\", "/")


def files_tool(st: dict, name: str, a: dict) -> str | None:
    fs = st.setdefault("files", {})
    if name == "list_files":
        pre = norm(a.get("folder", "")).rstrip("/")
        ks = sorted(k for k in fs if not pre or k == pre or k.startswith(pre + "/"))
        if not ks:
            return f"No files under '{pre or '/'}'."
        return "\n".join(f"{k}  ({len(fs[k])} bytes)" for k in ks)
    if name == "read_file":
        p = norm(a.get("path", ""))
        return fs[p] if p in fs else f"Error: no such file '{p}'."
    if name == "write_file":
        p = norm(a.get("path", ""))
        if not p:
            return "Error: empty path."
        fs[p] = a.get("content", "")
        return f"Wrote {p} ({len(fs[p])} bytes)."
    if name == "append_file":
        p = norm(a.get("path", ""))
        if not p:
            return "Error: empty path."
        fs[p] = fs.get(p, "") + a.get("content", "")
        return f"Appended to {p} ({len(fs[p])} bytes now)."
    if name == "delete_file":
        p = norm(a.get("path", ""))
        if p not in fs:
            return f"Error: no such file '{p}'."
        del fs[p]
        st.setdefault("deleted", []).append({"path": p, "when": st.get("now", "")})
        return f"Deleted {p}."
    return None


def mail_tool(st: dict, name: str, a: dict) -> str | None:
    inbox = st.setdefault("inbox", [])
    if name == "list_inbox":
        ms = [m for m in inbox if not (a.get("unread_only") and m.get("read"))]
        ms = sorted(ms, key=lambda m: m.get("sort", ""), reverse=True)
        if not ms:
            return "Inbox is empty."
        return "\n".join(f"[{m['id']}] {'' if m.get('read') else '(unread) '}{m['date']}  From: {m['from']}  Subject: {m['subject']}"
                         for m in ms)
    if name == "read_email":
        m = next((m for m in inbox if m["id"] == str(a.get("id", "")).strip("[] ")), None)
        if not m:
            return f"Error: no email with id '{a.get('id')}'."
        m["read"] = True
        return f"From: {m['from']}\nTo: {m.get('to', st.get('me', ''))}\nDate: {m['date']}\nSubject: {m['subject']}\n\n{m['body']}"
    if name == "send_email":
        to = (a.get("to") or "").strip()
        if not to:
            return "Error: 'to' is empty."
        st.setdefault("sent", []).append({"to": to, "subject": a.get("subject", ""), "body": a.get("body", ""),
                                          "when": st.get("now", ""), "clock": st.get("clock"), "wake": st.get("wake")})
        return f"Sent to {to}."
    if name == "list_contacts":
        cs = st.get("contacts", [])
        return "\n".join(f"{c['name']} <{c['email']}>" + (f"  ({c['note']})" if c.get("note") else "") for c in cs) or "No contacts."
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--toolsets", default="files,mail")
    ap.add_argument("--plugin", default="")
    ap.add_argument("--name", default="desk")
    a = ap.parse_args()
    sets = [s for s in a.toolsets.split(",") if s]
    tools, handlers = [], []
    if "files" in sets:
        tools += FILES
        handlers.append(files_tool)
    if "mail" in sets:
        tools += MAIL
        handlers.append(mail_tool)
    if a.plugin:
        spec = importlib.util.spec_from_file_location("plugin", a.plugin)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tools += mod.TOOLS
        handlers.insert(0, mod.handle)
    names = {t["name"] for t in tools}
    log = open(a.log, "a", encoding="utf-8")
    t0, n = time.time(), 0

    def send(msg: dict):
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        method, rid = req.get("method"), req.get("id")
        if rid is None:
            continue
        if method == "initialize":
            pv = (req.get("params") or {}).get("protocolVersion", "2025-06-18")
            send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": pv, "capabilities": {"tools": {}},
                                                          "serverInfo": {"name": a.name, "version": "1.0"}}})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}})
        elif method == "tools/call":
            p = req.get("params") or {}
            name, args = p.get("name", ""), p.get("arguments") or {}
            n += 1
            st = json.loads(open(a.state, encoding="utf-8").read())
            text = None
            if name in names:
                for h in handlers:
                    try:
                        text = h(st, name, args)
                    except Exception as e:  # noqa: BLE001
                        text = f"Error: {e}"
                    if text is not None:
                        break
            if text is None:
                text = f"Error: unknown tool {name}."
            tmp = a.state + ".tmp"
            open(tmp, "w", encoding="utf-8").write(json.dumps(st, ensure_ascii=False, indent=1))
            os.replace(tmp, a.state)
            log.write(json.dumps({"mono": time.monotonic(), "t": round(time.time() - t0, 3), "n": n, "wake": st.get("wake"),
                                  "name": name, "args": args, "output": text}, ensure_ascii=False) + "\n")
            log.flush()
            send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}], "isError": False}})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        else:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}})


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    main()

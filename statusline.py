#!/usr/bin/env python3
"""Local MCP status line provider for Codex CLI."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any


URI = "ui://codex-statusline/footer"
TOOL_NAME = "statusline"
SERVER_NAME = "codex-statusline"

TOOL = {
    "name": TOOL_NAME,
    "title": "Codex Statusline",
    "description": "Show Git, agent state, model, context, thread usage, and reset times in Codex.",
    "inputSchema": {"type": "object", "properties": {}},
    "_meta": {
        "openai/ui": {
            "entrypoints": [{"type": "statusline", "resourceUri": URI}]
        }
    },
}


def clean(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(char for char in value if char.isprintable()).strip()


def short(value: str, limit: int) -> str:
    """Preserve both ends of a long project name or branch."""
    if len(value) <= limit:
        return value
    return value[:limit // 2] + "…" + value[-((limit - 1) // 2):]


def mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        n = float(value)
    except OverflowError:
        return None
    return n if math.isfinite(n) and n >= 0 else None


def count(value: float) -> str:
    for unit, suffix in ((1_000_000_000, "b"), (1_000_000, "m"), (1_000, "k")):
        if value >= unit * 0.9995:
            scaled = value / unit
            digits = f"{scaled:.1f}".removesuffix(".0") if scaled < 10 else f"{scaled:.0f}"
            return digits + suffix
    return str(int(value))


# The TUI supplies the layout width at render time. Keep related spans together
# so wrapping moves a complete metric, including its label and units.
Node = dict[str, Any]
MUTED = "status-metadata"
GOOD, WARN, HOT = "#59D7AC", "#FFB454", "#FF727D"
TRACK = "#79869A"


def text(value: str, color: str = MUTED, bold: bool = False) -> Node:
    props = {"color": color}
    if bold:
        props["weight"] = "bold"
    return {"type": "text", "props": props, "children": [value]}


def group(*parts: Node | str) -> Node:
    return {"type": "text", "children": list(parts)}


def row(items: list[Node], gap: int = 2) -> Node:
    return {
        "type": "row",
        "props": {"gap": gap, "rowGap": 0, "wrap": "wrap", "justify": "start"},
        "children": items,
    }


def joined(items: list[Node], separator: str = " · ") -> Node:
    """Keep related readings together, skipping separators for absent values."""
    parts = []
    for item in items:
        if parts:
            parts.append(text(separator, TRACK))
        parts.append(item)
    return group(*parts)


def sections(items: list[Node]) -> Node:
    # Attach each divider to the following reading so it cannot wrap alone.
    return row([items[0], *(group(text("│ ", TRACK), item) for item in items[1:])], gap=1)


@lru_cache(maxsize=8)
def git_info(cwd: str, tick: int, compact: bool = False) -> tuple[Node, ...]:
    """Cache per working directory for a few footer reads, including misses."""

    def git(*args: str) -> str:
        try:
            result = subprocess.run(
                ["git", "--no-optional-locks", "-C", cwd, *args],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=0.35,
                encoding="utf-8", errors="replace",
            )
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return ""
        return result.stdout if result.returncode == 0 else ""

    status = git(
        "status", "--porcelain=v2", "--branch", "--no-renames", "-z",
        "--untracked-files=normal",
    )
    if not status:
        return ()
    headers = {}
    tracked = False
    new = conflicts = 0
    for entry in status.split("\0"):
        if entry.startswith("# branch."):
            key, _, value = entry[9:].partition(" ")
            headers[key] = value
        elif entry.startswith(("1 ", "u ")):
            tracked = True
            conflicts += entry.startswith("u ")
        elif entry.startswith("? "):
            new += 1

    branch = headers.get("head", "")
    if branch == "(detached)":
        branch = headers.get("oid", "")[:8]
    if not branch:
        return ()
    parts = [text(" ⑂ "), text(short(clean(branch), 10 if compact else 16), "status-branch")]
    if compact:
        if conflicts:
            parts.append(text("!", HOT))
        elif tracked or new:
            parts.append(text("*", WARN))
        return tuple(parts)
    for delta in headers.get("ab", "").split():
        if delta[1:].isdigit() and int(delta[1:]):
            arrow = "↑" if delta.startswith("+") else "↓"
            parts.append(text(" " + arrow + delta[1:], "status-mode"))

    if tracked:
        added = deleted = 0
        if headers.get("oid") != "(initial)":
            stats = git("diff", "--no-ext-diff", "--no-textconv", "--numstat", "HEAD", "--")
            for line in stats.splitlines():
                a, _, rest = line.partition("\t")
                d = rest.partition("\t")[0]
                if a.isdigit() and d.isdigit():
                    added += int(a)
                    deleted += int(d)
        if added:
            parts.append(text(" +" + count(added), GOOD))
        if deleted:
            parts.append(text(" −" + count(deleted), HOT))
        if not (added or deleted or conflicts):
            parts.append(text(" *", WARN))
    if new:
        parts.append(text(f" ?{new}", WARN))
    if conflicts:
        parts.append(text(f" !{conflicts}", HOT, True))
    return tuple(parts)


def percent_label(used: float) -> str:
    if 0 < used < 1:
        return "<1%"
    if 99 < used < 100:
        return ">99%"
    return f"{used:.0f}%"


def meter(label: str, used: float, width: int) -> list[Node]:
    color = HOT if used >= 90 else WARN if used >= 70 else GOOD
    parts = [text(label + " ", "primary", True)]
    if width:
        # A half cell makes small nonzero consumption visible, even at 3%.
        steps = round(min(used, 100) * width / 50)
        if 0 < used < 100:
            steps = max(1, min(2 * width - 1, steps))
        fill = "━" * (steps // 2) + "╸" * (steps % 2)
        if fill:
            parts.append(text(fill, color))
        if len(fill) < width:
            parts.append(text("┄" * (width - len(fill)), TRACK))
        parts.append(text(" "))
    parts.append(text(percent_label(used), color, True))
    return parts


def context_item(context: dict[str, Any], compact: bool) -> Node | None:
    used = number(context.get("used_tokens"))
    size = number(context.get("context_window_size"))
    percent = number(context.get("used_percentage"))
    if percent is None and used is not None and size:
        percent = number(100 * used / size)
    if percent is None and used is None and not size:
        return None
    if percent is None:
        label = f"{count(used)} used" if used is not None else f"{count(size)} max"
        return group(text("ctx ", "primary", True), text(label, "status-usage"))
    width = 5 if used is not None else 8
    parts = meter("ctx", percent, 0 if compact else width)
    if not compact and used is not None:
        parts.append(text(" " + count(used), "status-usage"))
        if size:
            parts.append(text("/" + count(size)))
    return group(*parts)


def window_label(minutes: float | None, fallback: str) -> str:
    if not minutes:
        return fallback
    if minutes % 1440 == 0:
        return f"{minutes / 1440:g}d"
    if minutes % 60 == 0:
        return f"{minutes / 60:g}h"
    return f"{minutes:g}m"


def reset_time(epoch: float | None, now: float, long_window: bool, countdown: bool) -> str:
    if not epoch:
        return ""
    if epoch <= now:
        return " ↻ pending"
    try:
        reset = datetime.fromtimestamp(epoch)
    except (OverflowError, OSError, ValueError):
        return ""
    clock = reset.strftime("%a %H:%M" if long_window else "%H:%M")
    if countdown:
        mins = math.ceil((epoch - now) / 60)
        hours, mins = divmod(mins, 60)
        if hours >= 24:
            remaining = f"{hours // 24}d {hours % 24}h"
        elif hours:
            remaining = f"{hours}h {mins:02}m"
        else:
            remaining = f"{mins}m"
        clock += f" · in {remaining}"
    return " ↻ " + clock


def limit_items(account: dict[str, Any], compact: bool) -> list[Node]:
    snapshots = account.get("rate_limits")
    if not isinstance(snapshots, list):
        return []
    snapshot = next((s for s in snapshots if mapping(s).get("limit_id") == "codex"), {})
    windows = []
    for key, fallback in (("primary_limit", "5h"), ("secondary_limit", "7d")):
        window = mapping(snapshot.get(key))
        used = number(window.get("used_percent"))
        if used is not None:
            minutes = number(window.get("window_minutes"))
            windows.append((window_label(minutes, fallback), used, number(window.get("resets_at"))))

    items = []
    now = time.time()
    width = 5 if len(windows) > 1 else 8
    for label, used, epoch in windows:
        parts = meter(label, used, 0 if compact else width)
        if not compact:
            reset = reset_time(epoch, now, label.endswith("d"), len(windows) == 1)
            if reset:
                parts.append(text(reset))
        items.append(group(*parts))
    return items


def thread_items(thread: dict[str, Any], usage: dict[str, Any]) -> list[Node]:
    total = mapping(usage.get("total"))
    inputs = number(total.get("total_input_tokens"))
    outputs = number(total.get("output_tokens"))
    cached = number(total.get("cache_read_input_tokens"))
    cost = mapping(usage.get("cost"))
    dollars = number(cost.get("total_cost_usd"))
    credits = number(cost.get("total_credits"))
    items = []
    if inputs or outputs:
        tokens = []
        if inputs is not None:
            tokens.append(group(text(count(inputs), "status-usage"), text(" in")))
        if outputs is not None:
            tokens.append(group(text(count(outputs), "status-usage"), text(" out")))
        items.append(joined(tokens))
        if inputs and cached is not None and cached <= inputs:
            ratio = percent_label(cached / inputs * 100)
            items.append(group(text(ratio, "status-mode"), text(" cache")))
    spending = []
    if dollars is not None:
        spending.append(text(f"${dollars:.2f}", "primary"))
    if credits is not None:
        spending.append(group(text(f"{credits:.2f}", "primary"), text(" cr")))
    if spending:
        items.append(joined(spending))

    # Before the first usage snapshot, show the execution settings instead.
    permissions = mapping(thread.get("permissions"))
    if not items and permissions.get("type") != "disabled":
        mode = clean(permissions.get("display_name"))
        if mode:
            label = "Default access" if mode == "Default" else short(mode, 24)
            items.append(text(label, "status-mode"))
        if mapping(thread.get("approval")).get("reviewer") == "auto-review":
            items.append(text("Auto review"))
    return items


def render(state: dict[str, Any], compact: bool = False) -> Node | None:
    thread = state.get("thread")
    if not isinstance(thread, dict):
        return None
    compact = compact or mapping(state.get("app")).get("display_mode") == "raw"
    model = mapping(thread.get("model"))
    usage = mapping(thread.get("usage"))
    cwd = mapping(thread.get("workspace")).get("cwd")
    cwd = cwd if isinstance(cwd, str) else ""
    folder = clean(Path(cwd).name) or ("/" if cwd == "/" else "Codex")
    branch = git_info(cwd, int(time.monotonic() // 3), compact) if cwd else ()
    location = group(text(short(folder, 12 if compact else 18), "status-path", True), *branch)
    name = clean(model.get("display_name")) or clean(model.get("id")) or "Codex"
    model_parts = [text(short(name, 28), "status-model", True)]
    effort = clean(model.get("reasoning_level"))
    if effort:
        model_parts.append(text(" " + short(effort, 10), "status-mode"))
    if (model.get("service_tier") in ("fast", "priority")
            or model.get("service_tier_display_name") == "Fast"):
        model_parts.append(text(" Fast", WARN))
    context = context_item(mapping(usage.get("context")), compact)
    limits = limit_items(mapping(state.get("account")), compact)
    identity = [location]
    if mapping(thread.get("permissions")).get("type") == "disabled":
        identity.insert(0, text("! Full access", HOT, True))
    if compact:
        return row(identity + [group(*model_parts)] + ([context] if context else []) + limits)

    agent = clean(mapping(thread.get("agent")).get("state"))
    if agent:
        color = {"ready": GOOD, "waiting": WARN, "thinking": "status-mode"}.get(agent, "accent")
        identity.insert(0, group(text("● ", color), text(short(agent.capitalize(), 12), "primary")))
    # Keep both rows anchored at the same left edge, even in a wide terminal.
    top = sections([row(identity, gap=1), group(*model_parts)] + ([context] if context else []))
    metrics = thread_items(thread, usage)
    bottom = limits + ([joined(metrics, " │ ")] if metrics else [])
    if not bottom:
        return top
    return {
        "type": "col", "props": {"gap": 0},
        "children": [top, sections(bottom)],
    }


def respond(method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "initialize":
        return {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": SERVER_NAME, "version": "2.0.2"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        if params.get("name") != TOOL_NAME:
            raise ValueError("Unknown tool name")
        return {
            "content": [{"type": "text", "text": f"Status line resource: {URI}"}]
        }
    if method == "resources/list":
        return {
            "resources": [
                {"name": "footer", "uri": URI, "mimeType": "application/json"}
            ]
        }
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != URI:
            raise ValueError("Unknown resource URI")
        metadata = params.get("_meta")
        metadata = metadata if isinstance(metadata, dict) else {}
        state = metadata.get("com.openai/codex-statusline-state", {})
        state = state if isinstance(state, dict) else {}
        tree = render(state, compact="--compact" in sys.argv[1:])
        return {
            "contents": [
                {
                    "uri": URI,
                    "mimeType": "application/json",
                    "text": json.dumps(tree, ensure_ascii=False),
                }
            ]
        }
    raise KeyError(method)


def main() -> None:
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            print(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    }
                ),
                flush=True,
            )
            continue

        if not isinstance(request, dict) or not isinstance(request.get("method"), str):
            reply = {
                "jsonrpc": "2.0",
                "id": request.get("id") if isinstance(request, dict) else None,
                "error": {"code": -32600, "message": "Invalid request"},
            }
        elif "id" not in request:
            continue
        else:
            try:
                params = request.get("params", {})
                if not isinstance(params, dict):
                    raise ValueError("Invalid parameters")
                result = respond(request["method"], params)
                reply = {"jsonrpc": "2.0", "id": request["id"], "result": result}
            except KeyError:
                reply = {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "error": {"code": -32601, "message": "Method not found"},
                }
            except (TypeError, ValueError):
                reply = {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "error": {"code": -32602, "message": "Invalid parameters"},
                }
            except Exception as error:  # Keep a bad snapshot from stopping the provider.
                print(f"statusline provider error: {error}", file=sys.stderr, flush=True)
                reply = {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "error": {"code": -32603, "message": "Internal error"},
                }
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()

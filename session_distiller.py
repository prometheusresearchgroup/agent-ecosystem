#!/usr/bin/env python3
"""
Session Distiller — converts Claude Code JSONL transcripts into daily context logs.

Reads raw JSONL session transcripts (50MB+) and produces condensed 5-20KB daily
markdown logs at /root/rhetroiluso/context/CLAUDE_YYYY-MM-DD.md.

Usage:
    python3 session_distiller.py                    # Process today
    python3 session_distiller.py --date 2026-02-28  # Process specific date
    python3 session_distiller.py --all              # Process all dates
    python3 session_distiller.py --status           # Show processing status
    python3 session_distiller.py --no-cortex        # Skip Cortex publishing

Python stdlib only — no third-party dependencies.
"""

import json
import os
import sys
import urllib.request
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone, timedelta
from collections import Counter, defaultdict
from dataclasses import dataclass, field

# ── Paths ────────────────────────────────────────────────────────────────────

JSONL_DIR = Path("/root/.claude/projects/-root")
CONTEXT_DIR = Path("/root/rhetroiluso/context")
MEMORY_DIR = Path("/root/.claude/projects/-root/memory")
STATE_FILE = Path(
    "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools/data/.distiller_state.json"
)
ECOSYSTEM_ROOT = "/root/rhetroiluso/"
CORTEX_URL = "http://localhost:8101"

# ── Truncation limits ────────────────────────────────────────────────────────

MAX_PROMPT_CHARS = 500
MAX_ASSISTANT_CHARS = 300
MAX_CMD_CHARS = 120
MAX_ERROR_CHARS = 200
MAX_ASSISTANT_PER_SESSION = 50
MAX_ERRORS_PER_SESSION = 20
MAX_COMMANDS = 100
MAX_OUTPUT_KB = 25


# ── Data structures ──────────────────────────────────────────────────────────


@dataclass
class SessionData:
    session_id: str
    jsonl_file: str
    start_ts: str = ""
    end_ts: str = ""
    prompts: list = field(default_factory=list)
    files_created: list = field(default_factory=list)
    files_modified: Counter = field(default_factory=Counter)
    commands: list = field(default_factory=list)
    agents: list = field(default_factory=list)
    assistant_texts: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    compactions: list = field(default_factory=list)
    tool_counts: Counter = field(default_factory=Counter)
    line_count: int = 0
    skipped_progress: int = 0
    parse_errors: int = 0


# ── State management ─────────────────────────────────────────────────────────


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {"last_run": "", "processed_files": {}}


def save_state(state: dict):
    state["last_run"] = datetime.now(timezone.utc).isoformat()
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    os.replace(str(tmp), str(STATE_FILE))


# ── JSONL scanning ───────────────────────────────────────────────────────────


def get_session_date(jsonl_path: Path) -> str:
    """Read first timestamped message and return its date (YYYY-MM-DD)."""
    with open(jsonl_path) as f:
        for line in f:
            try:
                msg = json.loads(line)
                ts = msg.get("timestamp", "")
                if ts and len(ts) >= 10:
                    return ts[:10]
            except (json.JSONDecodeError, KeyError):
                continue
    return ""


def scan_jsonl_files() -> list[dict]:
    """List all JSONL files with metadata."""
    results = []
    if not JSONL_DIR.exists():
        return results
    for p in JSONL_DIR.glob("*.jsonl"):
        try:
            size = p.stat().st_size
            if size < 100:
                continue
            results.append({"path": p, "name": p.name, "size": size})
        except OSError:
            continue
    return results


def find_files_for_date(target_date: str, all_files: list[dict]) -> list[dict]:
    """Return JSONL file info dicts whose session started on target_date."""
    matched = []
    for finfo in all_files:
        date = get_session_date(finfo["path"])
        if date == target_date:
            matched.append(finfo)
    return matched


# ── JSONL parsing ────────────────────────────────────────────────────────────


def _extract_user_text(content) -> str:
    """Extract actual user text from message content, filtering system injections."""
    if isinstance(content, str):
        if "<system-reminder>" in content:
            return ""
        return content.strip()

    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    text = block.get("text", "")
                    # Skip system-reminder injections
                    if "<system-reminder>" in text:
                        continue
                    # Skip hook-injected context blocks
                    if text.strip().startswith("<memory-context>"):
                        continue
                    parts.append(text.strip())
                elif block.get("type") == "tool_result":
                    # This is a tool result, not a user prompt
                    return ""
            elif isinstance(block, str):
                if "<system-reminder>" not in block:
                    parts.append(block.strip())
        return " ".join(p for p in parts if p)

    return ""


def _shorten_path(fp: str) -> str:
    """Shorten file path relative to ecosystem root."""
    if fp.startswith(ECOSYSTEM_ROOT):
        return fp[len(ECOSYSTEM_ROOT):]
    return fp


def parse_session(jsonl_path: Path) -> SessionData:
    """Stream-parse a JSONL file and extract key events."""
    sd = SessionData(session_id="", jsonl_file=jsonl_path.name)

    with open(jsonl_path) as f:
        for raw_line in f:
            sd.line_count += 1
            try:
                msg = json.loads(raw_line)
            except json.JSONDecodeError:
                sd.parse_errors += 1
                continue

            msg_type = msg.get("type", "")
            ts = msg.get("timestamp", "")

            # Track session boundaries
            if ts:
                if not sd.start_ts:
                    sd.start_ts = ts
                sd.end_ts = ts
            if not sd.session_id:
                sid = msg.get("sessionId", "")
                if sid:
                    sd.session_id = sid

            # SKIP: progress (52% of lines)
            if msg_type == "progress":
                sd.skipped_progress += 1
                continue

            # ── USER messages ────────────────────────────────────────────
            if msg_type == "user":
                message = msg.get("message", {})

                # Tool result → check for errors only
                if "toolUseResult" in msg:
                    tr = msg["toolUseResult"]
                    if isinstance(tr, str):
                        if "error" in tr.lower()[:20]:
                            if len(sd.errors) < MAX_ERRORS_PER_SESSION:
                                sd.errors.append((ts, tr[:MAX_ERROR_CHARS]))
                    elif isinstance(tr, dict):
                        stderr = tr.get("stderr", "")
                        if stderr and len(stderr.strip()) > 10:
                            if len(sd.errors) < MAX_ERRORS_PER_SESSION:
                                sd.errors.append(
                                    (ts, stderr.strip()[:MAX_ERROR_CHARS])
                                )
                    continue

                # Actual user prompt
                content = message.get("content", "")
                text = _extract_user_text(content)
                if text and len(text) > 5:
                    sd.prompts.append((ts, text[:MAX_PROMPT_CHARS]))

            # ── ASSISTANT messages ───────────────────────────────────────
            elif msg_type == "assistant":
                content_blocks = msg.get("message", {}).get("content", [])
                if not isinstance(content_blocks, list):
                    continue

                for block in content_blocks:
                    if not isinstance(block, dict):
                        continue
                    bt = block.get("type", "")

                    if bt == "text":
                        text = block.get("text", "").strip()
                        if (
                            len(text) > 20
                            and len(sd.assistant_texts) < MAX_ASSISTANT_PER_SESSION
                        ):
                            sd.assistant_texts.append(
                                (ts, text[:MAX_ASSISTANT_CHARS])
                            )

                    elif bt == "tool_use":
                        name = block.get("name", "")
                        inp = block.get("input", {})
                        if not isinstance(inp, dict):
                            inp = {}
                        sd.tool_counts[name] += 1

                        if name == "Bash":
                            desc = inp.get("description", "")
                            if not desc:
                                cmd = inp.get("command", "")
                                desc = cmd[:80] if cmd else ""
                            if desc and len(sd.commands) < MAX_COMMANDS:
                                sd.commands.append((ts, desc[:MAX_CMD_CHARS]))

                        elif name == "Write":
                            fp = inp.get("file_path", "")
                            if fp:
                                sd.files_created.append((ts, fp))

                        elif name == "Edit":
                            fp = inp.get("file_path", "")
                            if fp:
                                sd.files_modified[fp] += 1

                        elif name == "Agent":
                            desc = inp.get("description", "")
                            if desc:
                                sd.agents.append((ts, desc[:200]))

                    # Skip 'thinking' blocks entirely

            # ── SYSTEM messages ──────────────────────────────────────────
            elif msg_type == "system":
                subtype = msg.get("subtype", "")
                if subtype == "compact_boundary":
                    meta = msg.get("compactMetadata", {})
                    if isinstance(meta, dict):
                        sd.compactions.append(
                            (ts, meta.get("preTokens", 0))
                        )

    # Fallback session ID
    if not sd.session_id:
        sd.session_id = jsonl_path.stem

    return sd


# ── Markdown formatting ──────────────────────────────────────────────────────


def _ts_time(ts: str) -> str:
    """Extract HH:MM from ISO timestamp."""
    if len(ts) >= 16:
        return ts[11:16]
    return "??:??"


def _duration_str(start: str, end: str) -> str:
    """Human-readable duration between two ISO timestamps."""
    try:
        s = datetime.fromisoformat(start.replace("Z", "+00:00"))
        e = datetime.fromisoformat(end.replace("Z", "+00:00"))
        delta = e - s
        hours = int(delta.total_seconds() // 3600)
        mins = int((delta.total_seconds() % 3600) // 60)
        if hours > 0:
            return f"{hours}h {mins}m"
        return f"{mins}m"
    except Exception:
        return "?"


def _top_tools(tool_counts: Counter, n: int = 5) -> str:
    """Format top N tools as 'Bash(363) Read(230) ...'."""
    return " ".join(f"{name}({count})" for name, count in tool_counts.most_common(n))


def check_memory_freshness() -> list[dict]:
    """Check staleness of memory detail files."""
    now = datetime.now(timezone.utc)
    entries = []
    if not MEMORY_DIR.exists():
        return entries
    for md_file in sorted(MEMORY_DIR.glob("*.md")):
        try:
            mtime = datetime.fromtimestamp(md_file.stat().st_mtime, tz=timezone.utc)
            age_hours = (now - mtime).total_seconds() / 3600
            entries.append(
                {
                    "file": md_file.name,
                    "mtime": mtime.strftime("%Y-%m-%d %H:%M"),
                    "age_hours": age_hours,
                    "stale": age_hours > 48,
                }
            )
        except OSError:
            continue
    return entries


def format_daily_log(date_str: str, sessions: list[SessionData], _trimmed: bool = False) -> str:
    """Render condensed daily context log as markdown."""
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = []
    lines.append(f"# Claude Session Log — {date_str}")
    lines.append(f"<!-- Auto-generated by Session Distiller | Updated: {now_str} -->")
    lines.append("")

    # ── Sessions table ───────────────────────────────────────────────
    lines.append("## Sessions")
    lines.append(
        "| # | Session ID | Start | End | Duration | Prompts | Tools |"
    )
    lines.append("|---|-----------|-------|-----|----------|---------|-------|")
    for i, sd in enumerate(sessions, 1):
        sid = sd.session_id[:12] + "..." if len(sd.session_id) > 12 else sd.session_id
        total_tools = sum(sd.tool_counts.values())
        lines.append(
            f"| {i} | {sid} | {_ts_time(sd.start_ts)} | {_ts_time(sd.end_ts)} "
            f"| {_duration_str(sd.start_ts, sd.end_ts)} | {len(sd.prompts)} "
            f"| {_top_tools(sd.tool_counts)} |"
        )
    lines.append("")

    # ── User Requests ────────────────────────────────────────────────
    lines.append("## User Requests")
    lines.append("")
    for i, sd in enumerate(sessions, 1):
        if len(sessions) > 1:
            lines.append(
                f"### Session {i} ({_ts_time(sd.start_ts)}–{_ts_time(sd.end_ts)} UTC)"
            )
            lines.append("")

        prompts = sd.prompts
        # Trim if too many
        truncated = False
        if len(prompts) > 30:
            prompts = prompts[:30]
            truncated = True

        for ts, text in prompts:
            # Clean up for display — single line
            display = text.replace("\n", " ").strip()
            if len(display) > MAX_PROMPT_CHARS:
                display = display[:MAX_PROMPT_CHARS] + "..."
            lines.append(f"**{_ts_time(ts)}** — {display}")
            lines.append("")

        if truncated:
            lines.append(f"*... and {len(sd.prompts) - 30} more prompts*")
            lines.append("")

    # ── Files Changed ────────────────────────────────────────────────
    all_created = []
    all_modified = Counter()
    for sd in sessions:
        for _, fp in sd.files_created:
            all_created.append(_shorten_path(fp))
        for fp, count in sd.files_modified.items():
            all_modified[_shorten_path(fp)] += count

    if all_created or all_modified:
        lines.append("## Files Changed")
        lines.append("")

        if all_created:
            lines.append("### Created")
            # Deduplicate (Write can be called multiple times on same file)
            for fp in dict.fromkeys(all_created):
                lines.append(f"- `{fp}`")
            lines.append("")

        if all_modified:
            lines.append("### Modified")
            for fp, count in sorted(all_modified.items()):
                if count > 1:
                    lines.append(f"- `{fp}` ({count} edits)")
                else:
                    lines.append(f"- `{fp}`")
            lines.append("")

    # ── Commands Run ─────────────────────────────────────────────────
    all_commands = []
    for sd in sessions:
        all_commands.extend(sd.commands)

    if all_commands:
        lines.append("## Commands Run")
        for ts, desc in all_commands[:MAX_COMMANDS]:
            lines.append(f"- {_ts_time(ts)}: {desc}")
        if len(all_commands) > MAX_COMMANDS:
            lines.append(f"- *... and {len(all_commands) - MAX_COMMANDS} more*")
        lines.append("")

    # ── Agent Tasks ──────────────────────────────────────────────────
    all_agents = []
    for sd in sessions:
        all_agents.extend(sd.agents)

    if all_agents:
        lines.append("## Agent Tasks")
        for ts, desc in all_agents:
            lines.append(f"- {desc}")
        lines.append("")

    # ── Assistant Narrative ───────────────────────────────────────────
    all_texts = []
    for sd in sessions:
        all_texts.extend(sd.assistant_texts)

    if all_texts:
        lines.append("## Assistant Narrative")
        lines.append("")
        shown = all_texts[:MAX_ASSISTANT_PER_SESSION]
        for ts, text in shown:
            display = text.replace("\n", " ").strip()
            lines.append(f"- {_ts_time(ts)}: {display}")
        if len(all_texts) > MAX_ASSISTANT_PER_SESSION:
            lines.append(
                f"- *... and {len(all_texts) - MAX_ASSISTANT_PER_SESSION} more*"
            )
        lines.append("")

    # ── Errors ───────────────────────────────────────────────────────
    all_errors = []
    for sd in sessions:
        all_errors.extend(sd.errors)

    if all_errors:
        lines.append("## Errors")
        for ts, err in all_errors:
            err_display = err.replace("\n", " ").strip()[:MAX_ERROR_CHARS]
            lines.append(f"- {_ts_time(ts)}: `{err_display}`")
        lines.append("")

    # ── Context Compressions ─────────────────────────────────────────
    all_compactions = []
    for sd in sessions:
        all_compactions.extend(sd.compactions)

    if all_compactions:
        lines.append("## Context Compressions")
        lines.append("| Time | Pre-Tokens |")
        lines.append("|------|-----------|")
        for ts, pre_tokens in all_compactions:
            lines.append(f"| {_ts_time(ts)} | {pre_tokens:,} |")
        lines.append("")

    # ── Stats ────────────────────────────────────────────────────────
    total_lines = sum(sd.line_count for sd in sessions)
    total_skipped = sum(sd.skipped_progress for sd in sessions)
    total_prompts = sum(len(sd.prompts) for sd in sessions)
    total_tools = sum(sum(sd.tool_counts.values()) for sd in sessions)
    total_errors = sum(len(sd.errors) for sd in sessions)
    total_compactions = len(all_compactions)

    lines.append("## Stats")
    lines.append(
        f"- Lines: {total_lines:,} | Skipped: {total_skipped:,} "
        f"| Prompts: {total_prompts} | Tools: {total_tools} "
        f"| Errors: {total_errors} | Compressions: {total_compactions}"
    )
    lines.append("")

    # ── Memory File Freshness ────────────────────────────────────────
    freshness = check_memory_freshness()
    if freshness:
        lines.append("## Memory File Freshness")
        lines.append("| File | Last Modified | Age | Status |")
        lines.append("|------|--------------|-----|--------|")
        for entry in freshness:
            age_str = f"{entry['age_hours']:.1f}h"
            if entry["age_hours"] >= 24:
                age_str = f"{entry['age_hours'] / 24:.1f}d"
            status = "STALE" if entry["stale"] else "ok"
            lines.append(
                f"| {entry['file']} | {entry['mtime']} | {age_str} | {status} |"
            )
        lines.append("")

    output = "\n".join(lines)

    # Safety valve: if too large and we haven't already trimmed, trim and retry once
    if len(output) > MAX_OUTPUT_KB * 1024 and not _trimmed:
        for sd in sessions:
            sd.commands = sd.commands[:50]
            sd.assistant_texts = sd.assistant_texts[:15]
        return format_daily_log(date_str, sessions, _trimmed=True)

    return output


# ── Cortex publishing ────────────────────────────────────────────────────────


def publish_to_cortex(date_str: str, sessions: list[SessionData]):
    """Publish a summary insight to Memory Cortex."""
    total_prompts = sum(len(sd.prompts) for sd in sessions)
    total_tools = sum(sum(sd.tool_counts.values()) for sd in sessions)
    total_created = sum(len(sd.files_created) for sd in sessions)
    total_modified = sum(len(sd.files_modified) for sd in sessions)
    total_errors = sum(len(sd.errors) for sd in sessions)

    summary = (
        f"Session log distilled for {date_str}: "
        f"{len(sessions)} session(s), "
        f"{total_prompts} prompts, "
        f"{total_tools} tool calls, "
        f"{total_created} files created, "
        f"{total_modified} files modified, "
        f"{total_errors} errors. "
        f"Full log: /root/rhetroiluso/context/CLAUDE_{date_str}.md"
    )
    encoded = urllib.parse.quote(summary[:500])
    url = f"{CORTEX_URL}/ingest?text={encoded}&service=session_distiller"
    try:
        req = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(req, timeout=5):
            pass
    except Exception:
        pass


# ── Main orchestration ───────────────────────────────────────────────────────


def process_date(target_date: str, all_files: list[dict], state: dict,
                 publish: bool = True) -> bool:
    """Process all sessions for a given date. Returns True if work was done."""
    matched = find_files_for_date(target_date, all_files)
    if not matched:
        return False

    # Check if any files changed since last run
    changed = False
    for finfo in matched:
        prev = state.get("processed_files", {}).get(finfo["name"], {})
        if prev.get("last_size", 0) != finfo["size"]:
            changed = True
            break

    if not changed:
        return False

    # Parse all sessions for this date
    sessions = []
    for finfo in matched:
        sd = parse_session(finfo["path"])
        if sd.line_count > 0:
            sessions.append(sd)
            # Update state
            state.setdefault("processed_files", {})[finfo["name"]] = {
                "last_size": finfo["size"],
                "last_line_count": sd.line_count,
                "date": target_date,
            }

    if not sessions:
        return False

    # Sort by start timestamp
    sessions.sort(key=lambda s: s.start_ts)

    # Generate and write the daily log
    output = format_daily_log(target_date, sessions)
    CONTEXT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = CONTEXT_DIR / f"CLAUDE_{target_date}.md"
    tmp_path = out_path.with_suffix(".md.tmp")
    tmp_path.write_text(output, encoding="utf-8")
    os.replace(str(tmp_path), str(out_path))

    if publish:
        publish_to_cortex(target_date, sessions)

    total_lines = sum(sd.line_count for sd in sessions)
    print(
        f"[Distiller] {target_date}: {len(sessions)} session(s), "
        f"{total_lines:,} lines → {out_path.name} ({len(output):,} bytes)"
    )
    return True


def show_status():
    """Show current processing status."""
    state = load_state()
    all_files = scan_jsonl_files()

    print(f"JSONL directory: {JSONL_DIR}")
    print(f"Files found: {len(all_files)}")
    print(f"Last run: {state.get('last_run', 'never')}")
    print()

    # Group files by date
    dates = defaultdict(list)
    for finfo in all_files:
        date = get_session_date(finfo["path"])
        if date:
            dates[date].append(finfo)

    for date in sorted(dates.keys()):
        ctx_file = CONTEXT_DIR / f"CLAUDE_{date}.md"
        ctx_exists = ctx_file.exists()
        ctx_size = ctx_file.stat().st_size if ctx_exists else 0
        total_jsonl = sum(f["size"] for f in dates[date])
        status = f"({ctx_size:,}B)" if ctx_exists else "MISSING"
        print(
            f"  {date}: {len(dates[date])} session(s), "
            f"{total_jsonl / 1_000_000:.1f}MB JSONL → {status}"
        )

    print()
    freshness = check_memory_freshness()
    stale = [e for e in freshness if e["stale"]]
    if stale:
        print(f"Stale memory files ({len(stale)}):")
        for entry in stale:
            print(f"  {entry['file']}: {entry['age_hours'] / 24:.1f} days old")


def main():
    args = sys.argv[1:]
    publish = "--no-cortex" not in args
    args = [a for a in args if a != "--no-cortex"]

    if "--status" in args:
        show_status()
        return

    all_files = scan_jsonl_files()
    if not all_files:
        print("[Distiller] No JSONL files found.")
        return

    state = load_state()

    if "--all" in args:
        # Process all dates
        dates = set()
        for finfo in all_files:
            date = get_session_date(finfo["path"])
            if date:
                dates.add(date)

        worked = 0
        for date in sorted(dates):
            # Force reprocess in --all mode by clearing sizes
            for finfo in all_files:
                fname = finfo["name"]
                if fname in state.get("processed_files", {}):
                    state["processed_files"][fname]["last_size"] = 0

            if process_date(date, all_files, state, publish):
                worked += 1

        save_state(state)
        if worked == 0:
            print("[Distiller] No changes detected across any date.")
        else:
            print(f"[Distiller] Processed {worked} date(s).")

    elif "--date" in args:
        idx = args.index("--date")
        if idx + 1 >= len(args):
            print("Usage: --date YYYY-MM-DD")
            sys.exit(1)
        target = args[idx + 1]
        # Force reprocess for explicit date
        for finfo in all_files:
            fname = finfo["name"]
            if fname in state.get("processed_files", {}):
                d = get_session_date(finfo["path"])
                if d == target:
                    state["processed_files"][fname]["last_size"] = 0

        if not process_date(target, all_files, state, publish):
            print(f"[Distiller] No sessions found for {target}.")
        save_state(state)

    else:
        # Default: process today
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        process_date(today, all_files, state, publish)
        save_state(state)


if __name__ == "__main__":
    main()

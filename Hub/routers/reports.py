"""
Reports Router — serves markdown/txt/json reports from configurable directories.
No database. Reads files from disk and returns them as JSON.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/hub/reports")

REPORT_SOURCES = {
    "findings": {
        "label": "Research Findings",
        "path": Path("/root/rhetroiluso/Market App/findings_research"),
        "extensions": {".txt", ".md"},
    },
    "backtester": {
        "label": "Backtester Results",
        "path": Path("/root/rhetroiluso/Market App/trading_bot/backtester/results"),
        "extensions": {".md"},
    },
    "hourly": {
        "label": "Hourly Bot Reports",
        "path": Path("/root/rhetroiluso/Market App/trading_bot/logs/reports"),
        "extensions": {".json"},
    },
}


def _scan_dir(source_key: str) -> list[dict]:
    src = REPORT_SOURCES.get(source_key)
    if not src or not src["path"].exists():
        return []
    files = []
    for ext in src["extensions"]:
        files.extend(src["path"].glob(f"*{ext}"))
    result = []
    for f in sorted(files, key=lambda p: p.name):
        result.append({
            "id": f.stem,
            "filename": f.name,
            "source": source_key,
            "size_bytes": f.stat().st_size,
            "modified": datetime.fromtimestamp(
                f.stat().st_mtime, tz=timezone.utc
            ).isoformat(),
        })
    return result


def _extract_title(content: str, fallback: str) -> str:
    """Extract title from first non-empty line of text/markdown file."""
    for line in content.splitlines():
        stripped = line.strip().strip("=#- ")
        if stripped:
            return stripped[:100]
    return fallback


@router.get("")
def list_reports(
    source: str = Query(None, description="Filter by source: findings, backtester, hourly"),
):
    """List all available reports, optionally filtered by source."""
    if source:
        if source not in REPORT_SOURCES:
            raise HTTPException(
                400,
                f"Unknown source: {source}. Options: {list(REPORT_SOURCES.keys())}",
            )
        reports = _scan_dir(source)
    else:
        reports = []
        for key in REPORT_SOURCES:
            reports.extend(_scan_dir(key))

    return {
        "reports": reports,
        "count": len(reports),
        "sources": {k: v["label"] for k, v in REPORT_SOURCES.items()},
    }


@router.get("/{source}/{filename}")
def get_report(source: str, filename: str):
    """Read a specific report file and return its content."""
    if source not in REPORT_SOURCES:
        raise HTTPException(404, f"Unknown source: {source}")

    src = REPORT_SOURCES[source]
    file_path = src["path"] / filename

    # Security: prevent path traversal
    if not file_path.resolve().is_relative_to(src["path"].resolve()):
        raise HTTPException(403, "Path traversal not allowed")

    if not file_path.exists():
        raise HTTPException(404, f"Report not found: {filename}")

    modified = datetime.fromtimestamp(
        file_path.stat().st_mtime, tz=timezone.utc
    ).isoformat()

    # JSON files: parse and return structured
    if file_path.suffix == ".json":
        try:
            content = json.loads(file_path.read_text())
            return {
                "filename": filename,
                "source": source,
                "type": "json",
                "content": content,
                "modified": modified,
            }
        except json.JSONDecodeError:
            raise HTTPException(500, "Invalid JSON in report file")

    # Text/Markdown files: return as string
    content = file_path.read_text(encoding="utf-8", errors="replace")
    return {
        "filename": filename,
        "source": source,
        "type": "text",
        "title": _extract_title(content, filename),
        "content": content,
        "modified": modified,
    }

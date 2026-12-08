#!/usr/bin/env python3
"""
Theory Content Ingester — Scans time_ledger_theory/ and harmonic_parallel_compute/
for new or modified files and ingests summaries to the Memory Cortex.

Tracks last scan time in a state file. Only processes files modified since last scan.
Runs via cron every 2 hours, or on-demand.

Usage:
  python3 ingest_theory_content.py           # incremental (since last scan)
  python3 ingest_theory_content.py --full    # full rescan (all files)
"""

import os
import sys
import json
import time
import hashlib
import logging
import urllib.request
import urllib.parse
from datetime import datetime

logging.basicConfig(level=logging.INFO, format="%(asctime)s [ingest] %(message)s")
logger = logging.getLogger("theory_ingest")

CORTEX_URL = "http://localhost:8101"
STATE_FILE = "/var/lib/ww-theory-ingest-state.json"
ECOSYSTEM_ROOT = "/root/rhetroiluso"

# Directories to scan for content (non-code files)
SCAN_DIRS = [
    "project_prometheus/time_ledger_theory/tlt notes/theory",
    "project_prometheus/time_ledger_theory/tlt research/research_studies",
    "project_prometheus/time_ledger_theory/tlt research/surveys",
    "project_prometheus/time_ledger_theory/tlt research/theory_mapping",
    "project_prometheus/time_ledger_theory/tlt research/curiosities",
    "project_prometheus/time_ledger_theory/tlt tests/unaudited",
    "project_prometheus/time_ledger_theory/tlt tests/audited",
    "project_prometheus/time_ledger_theory/tlt results/unaudited",
    "project_prometheus/time_ledger_theory/tlt results/audited",
    "project_prometheus/harmonic_parallel_compute/outcomes_hypothosis",
    "project_prometheus/harmonic_parallel_compute/test_results",
    "project_prometheus/harmonic_parallel_compute/test_database",
]

# File extensions to ingest
EXTENSIONS = {".txt", ".md", ".py"}

# Max chars per ingest (Cortex has limits)
MAX_SUMMARY_CHARS = 800


def load_state():
    """Load last scan state (timestamps + hashes per file)."""
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            pass
    return {"last_scan": 0, "file_hashes": {}}


def save_state(state):
    """Save scan state."""
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def file_hash(filepath):
    """Quick hash of file content for change detection."""
    try:
        with open(filepath, "rb") as f:
            return hashlib.md5(f.read(8192)).hexdigest()
    except IOError:
        return ""


def extract_summary(filepath):
    """Extract a concise summary from a text/markdown file."""
    rel_path = os.path.relpath(filepath, ECOSYSTEM_ROOT)

    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read(4000)  # first 4KB
    except IOError:
        return None

    if not content.strip():
        return None

    lines = content.strip().split("\n")
    n_total_lines = sum(1 for _ in open(filepath, encoding="utf-8", errors="ignore"))

    # Extract title (first non-empty, non-separator line)
    title = ""
    for line in lines[:10]:
        stripped = line.strip().strip("=").strip("-").strip("#").strip()
        if stripped and len(stripped) > 3:
            title = stripped[:120]
            break

    # For Python files, extract docstring
    if filepath.endswith(".py"):
        in_docstring = False
        docstring_lines = []
        for line in lines[:30]:
            if '"""' in line or "'''" in line:
                if in_docstring:
                    break
                in_docstring = True
                # Get text after opening quotes
                after = line.split('"""', 1)[-1] if '"""' in line else line.split("'''", 1)[-1]
                if after.strip():
                    docstring_lines.append(after.strip())
                continue
            if in_docstring:
                docstring_lines.append(line.strip())
        if docstring_lines:
            title = " ".join(docstring_lines[:3])[:120]

    # Build summary
    summary = f"FILE: {rel_path} | LINES: {n_total_lines} | {title}"

    # Add key content indicators
    if "AUDITED" in content[:500].upper():
        summary += " | STATUS: audited"
    elif "UNAUDITED" in content[:500].upper():
        summary += " | STATUS: unaudited"

    if "CONTRADICTION" in content.upper() or "TENSION" in content.upper():
        n_tensions = content.upper().count("TENSION")
        n_contrad = content.upper().count("CONTRADICTION")
        summary += f" | TENSIONS: {n_tensions + n_contrad}"

    if "FOOTNOTE" in content.upper():
        n_footnotes = content.upper().count("FOOTNOTE")
        summary += f" | FOOTNOTES: {n_footnotes}"

    return summary[:MAX_SUMMARY_CHARS]


def ingest_to_cortex(text, service="theory_ingest"):
    """Push a summary to the Memory Cortex."""
    try:
        url = f"{CORTEX_URL}/ingest?text={urllib.parse.quote(text[:MAX_SUMMARY_CHARS])}&service={service}"
        req = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            result = json.loads(resp.read())
            return result.get("status") == "ingested"
    except Exception as e:
        logger.warning("Cortex ingest failed: %s", e)
        return False


def collect_files():
    """Collect all eligible files from scan directories."""
    files = []
    for scan_dir in SCAN_DIRS:
        full_dir = os.path.join(ECOSYSTEM_ROOT, scan_dir)
        if not os.path.isdir(full_dir):
            continue
        for root, dirs, filenames in os.walk(full_dir):
            # Skip __pycache__ and hidden directories
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
            for fname in filenames:
                ext = os.path.splitext(fname)[1].lower()
                if ext in EXTENSIONS:
                    files.append(os.path.join(root, fname))
    return files


def main():
    full_scan = "--full" in sys.argv

    state = load_state()
    last_hashes = state.get("file_hashes", {})

    all_files = collect_files()
    logger.info("Found %d files across %d directories", len(all_files), len(SCAN_DIRS))

    new_count = 0
    modified_count = 0
    unchanged_count = 0
    ingested_count = 0
    failed_count = 0

    new_hashes = {}

    for filepath in all_files:
        current_hash = file_hash(filepath)
        rel_path = os.path.relpath(filepath, ECOSYSTEM_ROOT)
        new_hashes[rel_path] = current_hash

        if not full_scan and rel_path in last_hashes:
            if last_hashes[rel_path] == current_hash:
                unchanged_count += 1
                continue
            else:
                modified_count += 1
        else:
            new_count += 1

        # Extract and ingest
        summary = extract_summary(filepath)
        if summary:
            success = ingest_to_cortex(summary)
            if success:
                ingested_count += 1
                logger.info("Ingested: %s", rel_path)
            else:
                failed_count += 1
                logger.warning("Failed: %s", rel_path)

            # Rate limit: don't hammer the Cortex
            time.sleep(0.1)

    # Detect STALE entries — files that existed in last scan but no longer exist
    stale_count = 0
    if last_hashes:
        current_rel_paths = set(new_hashes.keys())
        for old_path in last_hashes:
            if old_path not in current_rel_paths:
                stale_count += 1
                # Ingest a removal notice so downstream consumers know
                removal_notice = f"FILE REMOVED: {old_path} — no longer exists in scanned directories"
                ingest_to_cortex(removal_notice, service="theory_ingest")
                logger.info("Stale entry removed: %s", old_path)
                time.sleep(0.05)

    # Save state (only current files — stale entries are dropped from state)
    state["last_scan"] = time.time()
    state["last_scan_iso"] = datetime.utcnow().isoformat() + "Z"
    state["file_hashes"] = new_hashes
    save_state(state)

    logger.info(
        "Scan complete: %d new, %d modified, %d unchanged, %d ingested, %d failed, %d stale removed",
        new_count, modified_count, unchanged_count, ingested_count, failed_count, stale_count
    )

    # Summary ingest
    scan_summary = (
        f"THEORY INGEST SCAN {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}: "
        f"{new_count} new files, {modified_count} modified, {ingested_count} ingested "
        f"across time_ledger_theory and harmonic_parallel_compute"
    )
    ingest_to_cortex(scan_summary, service="theory_ingest")


if __name__ == "__main__":
    main()

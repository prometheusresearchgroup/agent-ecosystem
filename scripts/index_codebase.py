#!/usr/bin/env python3
"""Codebase Structure Indexer — scans key directories and stores file summaries
in the PROJECT/codebase_index FAISS store.

Extracts: file path, module docstring, class names, function signatures.
Runs nightly via cron or on-demand via POST /trigger/index-codebase.
"""

import ast
import os
import sys
import logging
import time

logger = logging.getLogger("codebase_indexer")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")

# Wire up memory package
_PT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)

from memory.store import _get_store
from memory.tiers import MemoryTier

# Directories to scan (relative to ecosystem root)
ECOSYSTEM_ROOT = "/root/rhetroiluso"
SCAN_DIRS = [
    # Living Brain (canonical home: project_prometheus/living_brain/)
    "project_prometheus/living_brain/memory",
    "project_prometheus/living_brain/Memory Cortex",
    "project_prometheus/living_brain/creative_sandbox",
    # Productivity Tools
    "Wiggle Worm Media/Productivity Tools/scripts",
    "Wiggle Worm Media/Productivity Tools/ai_router.py",
    "Wiggle Worm Media/Productivity Tools/health_monitor.py",
    "Wiggle Worm Media/Productivity Tools/CIA Intel",
    "Wiggle Worm Media/Productivity Tools/Financial Reporting",
    "Wiggle Worm Media/Productivity Tools/AI Audit",
    "Wiggle Worm Media/Productivity Tools/Hub",
    "Wiggle Worm Media/Productivity Tools/Orchestrator",
    "Wiggle Worm Media/Productivity Tools/Content Pipeline",
    "Wiggle Worm Media/Productivity Tools/Approval Hub",
    "Wiggle Worm Media/Productivity Tools/Production Studio",
    # Trading Bot
    "Market App/trading_bot/indicators",
    "Market App/trading_bot/engine",
    "Market App/trading_bot/funds",
    "Market App/trading_bot/trading",
    "Market App/trading_bot/scheduler",
    "Market App/trading_bot/dashboard",
    "Market App/trading_bot/backtester",
    "Market App/trading_bot/memory_bridge.py",
    # Project Prometheus — physics simulation
    "project_prometheus/prometheus_sim/src/prometheus_sim/core",
    "project_prometheus/prometheus_sim/src/prometheus_sim/dynamics",
    "project_prometheus/prometheus_sim/src/prometheus_sim/batches",
    "project_prometheus/prometheus_sim/src/prometheus_sim/visualization",
    "project_prometheus/prometheus_sim/src/prometheus_sim/analysis",
    "project_prometheus/prometheus_sim/src/prometheus_sim/storage",
    "project_prometheus/prometheus_sim/src/prometheus_sim/runner.py",
]

# File extensions to index
EXTENSIONS = {".py"}

# Max file size to parse (skip giant files)
MAX_FILE_SIZE = 100_000  # 100KB


def extract_python_summary(filepath: str) -> str | None:
    """Extract a structured summary from a Python file."""
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()

        if len(content) > MAX_FILE_SIZE:
            return None

        tree = ast.parse(content)

        # Module docstring
        docstring = ast.get_docstring(tree) or ""
        if docstring:
            docstring = docstring.split("\n")[0][:200]  # First line only

        # Classes
        classes = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                class_doc = ast.get_docstring(node) or ""
                class_doc = class_doc.split("\n")[0][:100] if class_doc else ""
                methods = [
                    n.name for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not n.name.startswith("_")
                ]
                classes.append({
                    "name": node.name,
                    "doc": class_doc,
                    "methods": methods[:10],
                })

        # Top-level functions
        functions = []
        for node in ast.iter_child_nodes(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_doc = ast.get_docstring(node) or ""
                func_doc = func_doc.split("\n")[0][:100] if func_doc else ""
                # Get argument names
                args = [a.arg for a in node.args.args if a.arg != "self"][:6]
                functions.append({
                    "name": node.name,
                    "args": args,
                    "doc": func_doc,
                    "is_async": isinstance(node, ast.AsyncFunctionDef),
                })

        # Build summary text
        rel_path = os.path.relpath(filepath, ECOSYSTEM_ROOT)
        parts = [f"FILE: {rel_path}"]
        if docstring:
            parts.append(f"PURPOSE: {docstring}")

        line_count = len(content.split("\n"))
        parts.append(f"LINES: {line_count}")

        if classes:
            for cls in classes:
                cls_desc = f"CLASS {cls['name']}"
                if cls["doc"]:
                    cls_desc += f" — {cls['doc']}"
                if cls["methods"]:
                    cls_desc += f" | methods: {', '.join(cls['methods'])}"
                parts.append(cls_desc)

        if functions:
            pub_funcs = [f for f in functions if not f["name"].startswith("_")]
            if pub_funcs:
                func_strs = []
                for fn in pub_funcs[:8]:
                    prefix = "async " if fn["is_async"] else ""
                    sig = f"{prefix}{fn['name']}({', '.join(fn['args'])})"
                    if fn["doc"]:
                        sig += f" — {fn['doc']}"
                    func_strs.append(sig)
                parts.append("FUNCTIONS: " + " | ".join(func_strs))

        return "\n".join(parts)

    except Exception as e:
        logger.debug("Failed to parse %s: %s", filepath, e)
        return None


def collect_files() -> list[str]:
    """Collect all Python files from scan directories."""
    files = []
    for scan_path in SCAN_DIRS:
        full_path = os.path.join(ECOSYSTEM_ROOT, scan_path)
        if os.path.isfile(full_path):
            if any(full_path.endswith(ext) for ext in EXTENSIONS):
                files.append(full_path)
        elif os.path.isdir(full_path):
            for root, _dirs, filenames in os.walk(full_path):
                # Skip __pycache__, venv, .git
                if any(skip in root for skip in ("__pycache__", "venv", ".git", "node_modules")):
                    continue
                for fn in filenames:
                    if any(fn.endswith(ext) for ext in EXTENSIONS):
                        files.append(os.path.join(root, fn))
    return sorted(set(files))


def run_index():
    """Main indexing function."""
    logger.info("Starting codebase structure index scan")
    start = time.time()

    store = _get_store(MemoryTier.PROJECT, "codebase_index")
    files = collect_files()
    logger.info("Found %d Python files to index", len(files))

    indexed = 0
    skipped = 0

    for filepath in files:
        summary = extract_python_summary(filepath)
        if not summary:
            skipped += 1
            continue

        rel_path = os.path.relpath(filepath, ECOSYSTEM_ROOT)

        # Check if we already have a recent index entry for this file
        # (avoid re-indexing unchanged files)
        try:
            mod_time = os.path.getmtime(filepath)
            existing = store.conn.execute(
                "SELECT created_at FROM memories WHERE deleted = 0 AND tags LIKE ? "
                "ORDER BY created_at DESC LIMIT 1",
                (f"%file:{rel_path}%",),
            ).fetchone()
            if existing and existing[0] > mod_time:
                skipped += 1
                continue
        except Exception:
            pass

        # Store the summary
        tags = [f"file:{rel_path}", "codebase_index"]
        # Add directory as tag too
        dir_name = os.path.dirname(rel_path).replace("/", "_")
        if dir_name:
            tags.append(f"dir:{dir_name}")

        try:
            store.store(summary, source=f"codebase_index:{rel_path}", tags=tags)
            indexed += 1
        except Exception as e:
            logger.warning("Failed to store index for %s: %s", rel_path, e)
            skipped += 1

    elapsed = time.time() - start
    logger.info("Codebase index complete: %d indexed, %d skipped, %.1fs elapsed",
                indexed, skipped, elapsed)
    return {"indexed": indexed, "skipped": skipped, "elapsed": round(elapsed, 1)}


if __name__ == "__main__":
    run_index()

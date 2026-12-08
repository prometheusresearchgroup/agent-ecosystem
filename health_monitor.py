#!/usr/bin/env python3
"""
Wiggleworm Health Monitor
Polls /health on all services every minute (via cron).
Writes:
  /var/log/ww-health-summary.json  — current state of all services (overwritten each run)
  /var/log/ww-health.log           — append log of failures + recoveries

Usage:
  python3 health_monitor.py           # normal cron run
  python3 health_monitor.py --status  # print current summary to stdout and exit
"""
import json
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

SERVICES = [
    {"name": "financial_reporting", "port": 8091, "url": "http://localhost:8091/health"},
    {"name": "ez_report_rendering", "port": 8092, "url": "http://localhost:8092/health"},
    {"name": "email_agent_api",     "port": 8090, "url": "http://localhost:8090/health"},
    {"name": "book_editor",         "port": 8095, "url": "http://localhost:8095/health"},
    {"name": "approval_hub",        "port": 8096, "url": "http://localhost:8096/health"},
    {"name": "trading_bot",         "port": 8080, "url": "http://localhost:8080/status"},
    {"name": "orchestrator",        "port": 8097, "url": "http://localhost:8097/health"},
    {"name": "content_pipeline",    "port": 8098, "url": "http://localhost:8098/health"},
    {"name": "ai_audit",            "port": 8099, "url": "http://localhost:8099/health"},
    {"name": "hub",                 "port": 8100, "url": "http://localhost:8100/health"},
    {"name": "memory_cortex",       "port": 8101, "url": "http://localhost:8101/status"},
    {"name": "cia_intel",           "port": 8102, "url": "http://localhost:8102/health"},
]

SUMMARY_PATH = Path("/var/log/ww-health-summary.json")
LOG_PATH     = Path("/var/log/ww-health.log")
TIMEOUT      = 5  # seconds per check


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def check_service(svc: dict) -> dict:
    try:
        with urllib.request.urlopen(svc["url"], timeout=TIMEOUT) as resp:
            body = json.loads(resp.read())
            return {
                "name":    svc["name"],
                "port":    svc["port"],
                "status":  "up",
                "http":    resp.status,
                "detail":  body,
                "checked": _ts(),
            }
    except urllib.error.HTTPError as e:
        return {"name": svc["name"], "port": svc["port"], "status": "error",
                "http": e.code, "detail": str(e), "checked": _ts()}
    except Exception as e:
        return {"name": svc["name"], "port": svc["port"], "status": "down",
                "http": None, "detail": str(e), "checked": _ts()}


def load_previous_summary() -> dict:
    if SUMMARY_PATH.exists():
        try:
            return json.loads(SUMMARY_PATH.read_text())
        except Exception:
            pass
    return {}


def write_log(line: str):
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_PATH, "a") as f:
        f.write(line + "\n")


def run():
    previous = {s["name"]: s.get("status") for s in load_previous_summary().get("services", [])}
    results = [check_service(s) for s in SERVICES]

    up   = [r for r in results if r["status"] == "up"]
    down = [r for r in results if r["status"] != "up"]

    summary = {
        "timestamp":  _ts(),
        "up_count":   len(up),
        "down_count": len(down),
        "all_ok":     len(down) == 0,
        "services":   results,
    }

    # Write summary (overwrites)
    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2))

    # Log state transitions
    for r in results:
        prev = previous.get(r["name"])
        curr = r["status"]
        if curr != "up" and prev == "up":
            write_log(f"[{_ts()}] DOWN   {r['name']} (port {r['port']}): {r['detail']}")
        elif curr == "up" and prev is not None and prev != "up":
            write_log(f"[{_ts()}] RECOVER {r['name']} (port {r['port']})")
        elif curr != "up":
            # Persistently down — log every run so cron log shows it
            write_log(f"[{_ts()}] STILL_DOWN {r['name']} (port {r['port']}): {r['detail']}")

    return summary


def print_status():
    """Human-readable status for --status flag."""
    if not SUMMARY_PATH.exists():
        print("No health summary found. Run without --status to generate.")
        return
    data = json.loads(SUMMARY_PATH.read_text())
    print(f"\nWiggleworm Service Health — {data['timestamp']}")
    print(f"{'='*60}")
    for s in data["services"]:
        icon = "✅" if s["status"] == "up" else "❌"
        print(f"  {icon} {s['name']:<25} port {s['port']}  [{s['status']}]")
    print(f"{'='*60}")
    print(f"  {data['up_count']}/{len(data['services'])} services up\n")


if __name__ == "__main__":
    if "--status" in sys.argv:
        print_status()
    else:
        summary = run()
        if not summary["all_ok"]:
            down_names = [s["name"] for s in summary["services"] if s["status"] != "up"]
            print(f"[{_ts()}] ALERT: {len(down_names)} service(s) down: {', '.join(down_names)}")
            sys.exit(1)

"""
Aggregation endpoints — cross-service health checks and dashboard overview.
"""
import os
import asyncio

import httpx
from fastapi import APIRouter

from config import SERVICES, DEPARTMENTS

router = APIRouter(prefix="/hub")


async def _check_service(svc: dict, client: httpx.AsyncClient) -> dict:
    """Ping a service's health endpoint."""
    url = f"{svc['base_url']}{svc['health_endpoint']}"
    token = os.getenv(svc.get("token_env", ""), "")
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = await client.get(url, headers=headers, timeout=5.0)
        return {
            "id": svc["id"],
            "name": svc["name"],
            "port": svc["port"],
            "status": "up" if resp.status_code == 200 else "degraded",
            "code": resp.status_code,
        }
    except Exception:
        return {
            "id": svc["id"],
            "name": svc["name"],
            "port": svc["port"],
            "status": "down",
            "code": 0,
        }


async def _fetch_summary(svc: dict, client: httpx.AsyncClient) -> dict:
    """Fetch summary data from a service's summary endpoints."""
    token = os.getenv(svc.get("token_env", ""), "")
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    summary = {}
    for endpoint in svc.get("summary_endpoints", []):
        url = f"{svc['base_url']}{endpoint}"
        try:
            resp = await client.get(url, headers=headers, timeout=5.0)
            if resp.status_code == 200:
                summary[endpoint] = resp.json()
        except Exception:
            summary[endpoint] = None
    return summary


@router.get("/health")
async def hub_health():
    """Parallel health check on all registered services."""
    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            *[_check_service(svc, client) for svc in SERVICES],
            return_exceptions=True,
        )

    services = []
    up_count = 0
    for r in results:
        if isinstance(r, Exception):
            continue
        services.append(r)
        if r["status"] == "up":
            up_count += 1

    return {
        "total": len(SERVICES),
        "up": up_count,
        "down": len(SERVICES) - up_count,
        "services": services,
    }


@router.get("/overview")
async def hub_overview():
    """Dashboard overview — health + summary data for all services."""
    async with httpx.AsyncClient() as client:
        health_tasks = [_check_service(svc, client) for svc in SERVICES]
        summary_tasks = [_fetch_summary(svc, client) for svc in SERVICES]
        all_results = await asyncio.gather(
            *health_tasks, *summary_tasks,
            return_exceptions=True,
        )

    n = len(SERVICES)
    health_results = all_results[:n]
    summary_results = all_results[n:]

    services = []
    up_count = 0
    for i, svc in enumerate(SERVICES):
        health = health_results[i] if not isinstance(health_results[i], Exception) else {
            "status": "error", "code": 0
        }
        summary = summary_results[i] if not isinstance(summary_results[i], Exception) else {}

        if isinstance(health, dict) and health.get("status") == "up":
            up_count += 1

        services.append({
            **svc,
            "health": health if isinstance(health, dict) else {"status": "error"},
            "summary": summary if isinstance(summary, dict) else {},
        })

    return {
        "total": n,
        "up": up_count,
        "services": services,
    }


@router.get("/services")
def hub_services():
    """Return service registry for frontend navigation."""
    return {"services": SERVICES}


@router.get("/departments")
def hub_departments():
    """Return department configuration."""
    return {"departments": DEPARTMENTS}

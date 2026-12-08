"""
Hub API Client — async HTTP client for the Hub backend (localhost:8100).
Used by the TUI app to fetch data from all services via the Hub proxy.
"""
import httpx

BASE = "http://localhost:8100"
TIMEOUT = 15.0


async def hub_get(path: str) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(f"{BASE}{path}")
            if r.status_code == 200:
                return r.json()
    except Exception:
        pass
    return None


async def hub_post(path: str, body: dict) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.post(f"{BASE}{path}", json=body)
            return r.json()
    except Exception:
        pass
    return None


async def health() -> dict:
    return await hub_get("/hub/health") or {"total": 0, "up": 0, "services": []}


async def overview() -> dict:
    return await hub_get("/hub/overview") or {"total": 0, "up": 0, "services": []}


async def services() -> list:
    data = await hub_get("/hub/services")
    return (data or {}).get("services", [])


async def departments() -> dict:
    data = await hub_get("/hub/departments")
    return (data or {}).get("departments", {})


async def proxy_get(svc_id: str, path: str) -> dict | None:
    return await hub_get(f"/api/{svc_id}/{path}")


async def proxy_post(svc_id: str, path: str, body: dict) -> dict | None:
    return await hub_post(f"/api/{svc_id}/{path}", body)


async def claude(message: str) -> dict:
    return await hub_post("/hub/claude", {"message": message}) or {
        "response": "Error: Hub API unreachable", "status": "error"
    }

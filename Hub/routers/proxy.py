"""
Generic Reverse Proxy — routes /api/{service_id}/{path} to backend services.
Injects per-service bearer tokens from env. Frontend only talks to port 8100.
"""
import os

import httpx
from fastapi import APIRouter, Request, Response, HTTPException

from config import get_service

router = APIRouter()


@router.api_route("/api/{service_id}/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def proxy(service_id: str, path: str, request: Request):
    svc = get_service(service_id)
    if not svc:
        raise HTTPException(404, f"Unknown service: {service_id}")

    target_url = f"{svc['base_url']}/{path}"
    if request.query_params:
        target_url += f"?{request.query_params}"

    headers = {}
    token = os.getenv(svc.get("token_env", ""), "")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    content_type = request.headers.get("content-type", "")
    if content_type:
        headers["Content-Type"] = content_type

    body = None
    if request.method in ("POST", "PATCH", "PUT"):
        body = await request.body()

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(
                method=request.method,
                url=target_url,
                content=body,
                headers=headers,
            )
    except httpx.ConnectError:
        return Response(
            content=f'{{"error": "Service {service_id} unreachable (port {svc["port"]})"}}'.encode(),
            status_code=502,
            media_type="application/json",
        )
    except httpx.TimeoutException:
        return Response(
            content=f'{{"error": "Service {service_id} timeout"}}'.encode(),
            status_code=504,
            media_type="application/json",
        )

    return Response(
        content=resp.content,
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type", "application/json"),
    )

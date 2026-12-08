"""
Hub Configuration — Service Registry & Department Map

Adding a new service: append one dict to SERVICES.
The Hub's proxy, navigation, health checks, and dashboard all derive from this registry.
"""

import os

DEPARTMENTS = {
    "wiggleworm": {
        "display_name": "Wiggleworm Media",
        "short_name": "WW Media",
        "color": "#4488ff",
        "entity_key": "wiggleworm",
    },
    "dengjen": {
        "display_name": "DengJen Entertainment",
        "short_name": "DengJen",
        "color": "#44ff44",
        "entity_key": "dengjen",
    },
    "lizard_brain": {
        "display_name": "Lizard Brain",
        "short_name": "Lizard Brain",
        "color": "#ffaa00",
        "entity_key": "lizard_brain",
    },
    "basement_productions": {
        "display_name": "Basement Productions",
        "short_name": "Basement",
        "color": "#ff4444",
        "entity_key": "basement_productions",
    },
}

SERVICES = [
    {
        "id": "trading_bot",
        "name": "Trading Bot",
        "port": 8080,
        "base_url": "http://localhost:8080",
        "health_endpoint": "/status",
        "token_env": "BOT_API_TOKEN",
        "department": "wiggleworm",
        "autonomous": True,
        "panel": "trading",
        "summary_endpoints": ["/overview"],
        "icon": "BOT",
    },
    {
        "id": "financial_reporting",
        "name": "Financial Reporting",
        "port": 8091,
        "base_url": "http://localhost:8091",
        "health_endpoint": "/health",
        "token_env": "FINANCIAL_BEARER_TOKEN",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "financial",
        "summary_endpoints": ["/health"],
        "icon": "FIN",
    },
    {
        "id": "ez_rendering",
        "name": "EZ Report Rendering",
        "port": 8092,
        "base_url": "http://localhost:8092",
        "health_endpoint": "/health",
        "token_env": "EZ_REPORT_BEARER_TOKEN",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "rendering",
        "summary_endpoints": ["/health"],
        "icon": "RPT",
    },
    {
        "id": "book_editor",
        "name": "Book Editor",
        "port": 8095,
        "base_url": "http://localhost:8095",
        "health_endpoint": "/health",
        "token_env": "BOOK_EDITOR_TOKEN",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "book_editor",
        "summary_endpoints": ["/projects"],
        "icon": "BOOK",
    },
    {
        "id": "approval_hub",
        "name": "Approval Hub",
        "port": 8096,
        "base_url": "http://localhost:8096",
        "health_endpoint": "/health",
        "token_env": "APPROVAL_HUB_BEARER_TOKEN",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "approvals",
        "summary_endpoints": ["/queue"],
        "icon": "OK?",
    },
    {
        "id": "orchestrator",
        "name": "Orchestrator",
        "port": 8097,
        "base_url": "http://localhost:8097",
        "health_endpoint": "/health",
        "token_env": "ORCHESTRATOR_BEARER_TOKEN",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "orchestrator",
        "summary_endpoints": ["/runs?limit=5"],
        "icon": "ORCH",
    },
    {
        "id": "content_pipeline",
        "name": "Content Pipeline",
        "port": 8098,
        "base_url": "http://localhost:8098",
        "health_endpoint": "/health",
        "token_env": "CONTENT_PIPELINE_BEARER_TOKEN",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "content",
        "summary_endpoints": ["/content?limit=5"],
        "icon": "CONT",
    },
    {
        "id": "ai_audit",
        "name": "AI Audit Dept",
        "port": 8099,
        "base_url": "http://localhost:8099",
        "health_endpoint": "/health",
        "token_env": "AI_AUDIT_BEARER_TOKEN",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "audit",
        "summary_endpoints": ["/audits?limit=5"],
        "icon": "AUD",
    },
    {
        "id": "memory_cortex",
        "name": "Memory Cortex",
        "port": 8101,
        "base_url": "http://localhost:8101",
        "health_endpoint": "/status",
        "token_env": "",
        "department": "wiggleworm",
        "autonomous": True,
        "panel": "memory",
        "summary_endpoints": ["/status", "/stores"],
        "icon": "MEM",
    },
    {
        "id": "cia_intel",
        "name": "CIA Intelligence",
        "port": 8102,
        "base_url": "http://localhost:8102",
        "health_endpoint": "/health",
        "token_env": "CIA_INTEL_BEARER_TOKEN",
        "department": "basement_productions",
        "autonomous": False,
        "panel": "intel",
        "summary_endpoints": ["/stats", "/briefs?limit=1"],
        "icon": "CIA",
    },
    {
        "id": "prometheus_sim",
        "name": "Project Prometheus",
        "port": 8103,
        "base_url": "http://localhost:8103",
        "health_endpoint": "/health",
        "token_env": "",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "prometheus",
        "summary_endpoints": ["/summary"],
        "icon": "PHY",
    },
    {
        "id": "production_studio",
        "name": "Production Studio",
        "port": 8104,
        "base_url": "http://localhost:8104",
        "health_endpoint": "/health",
        "token_env": "PRODUCTION_STUDIO_TOKEN",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "studio",
        "summary_endpoints": ["/projects"],
        "icon": "PROD",
    },
    {
        "id": "reports",
        "name": "Reports Library",
        "port": 8100,
        "base_url": "http://localhost:8100",
        "health_endpoint": "/health",
        "token_env": "",
        "department": "wiggleworm",
        "autonomous": False,
        "panel": "reports",
        "summary_endpoints": ["/hub/reports?source=findings"],
        "icon": "DOC",
    },
]


def get_service(service_id: str) -> dict | None:
    for svc in SERVICES:
        if svc["id"] == service_id:
            return svc
    return None


def get_service_token(service_id: str) -> str:
    svc = get_service(service_id)
    if not svc:
        return ""
    return os.getenv(svc["token_env"], "")

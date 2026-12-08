"""
Financial projection / forecast endpoints.
"""
from fastapi import APIRouter, HTTPException, Query

from db.session import VALID_ENTITIES
from services.forecasting import generate_forecast, SCENARIOS

router = APIRouter()


@router.get("/entity/{entity}/forecast")
def entity_forecast(
    entity: str,
    scenario: str = Query("base", regex="^(bear|base|bull)$"),
    months: int = Query(12, ge=1, le=36),
):
    if entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'")
    return generate_forecast(entity, scenario=scenario, months_ahead=months)


@router.get("/consolidated/forecast")
def consolidated_forecast(
    scenario: str = Query("base", regex="^(bear|base|bull)$"),
    months: int = Query(12, ge=1, le=36),
):
    """Consolidated 12-month forecast across all entities."""
    entity_forecasts = {}
    combined_months: dict[str, dict] = {}

    for entity in VALID_ENTITIES:
        forecast = generate_forecast(entity, scenario=scenario, months_ahead=months)
        entity_forecasts[entity] = forecast

        for m in forecast["projection"]:
            key = m["month"]
            if key not in combined_months:
                combined_months[key] = {
                    "month": key,
                    "projected_revenue": 0.0,
                    "projected_expenses": 0.0,
                    "projected_net": 0.0,
                }
            combined_months[key]["projected_revenue"] += m["projected_revenue"]
            combined_months[key]["projected_expenses"] += m["projected_expenses"]
            combined_months[key]["projected_net"] += m["projected_net"]

    projection = sorted(combined_months.values(), key=lambda x: x["month"])

    return {
        "scenario": scenario,
        "months_ahead": months,
        "entities": {e: f["12_month_net"] for e, f in entity_forecasts.items()},
        "consolidated_12_month_net": round(sum(f["12_month_net"] for f in entity_forecasts.values()), 2),
        "consolidated_projection": [
            {k: round(v, 2) if isinstance(v, float) else v for k, v in m.items()}
            for m in projection
        ],
    }

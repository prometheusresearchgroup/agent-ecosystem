"""
Capital accounts — contributions, draws, loans.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from db.session import get_session, VALID_ENTITIES
from db.schema import Capital, CapitalType

router = APIRouter()


def _validate_entity(entity: str):
    if entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'")


class CapitalEventIn(BaseModel):
    date: date
    amount: float
    contributor: str
    type: str = "CONTRIBUTION"  # CONTRIBUTION | DRAW | LOAN
    notes: Optional[str] = None


@router.get("/entity/{entity}/capital")
def get_capital(entity: str):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        events = session.query(Capital).order_by(Capital.date.desc()).all()
        contributions = sum(e.amount for e in events if e.type == CapitalType.CONTRIBUTION)
        draws = sum(e.amount for e in events if e.type == CapitalType.DRAW)
        loans = sum(e.amount for e in events if e.type == CapitalType.LOAN)

        return {
            "entity": entity,
            "total_contributions": round(contributions, 2),
            "total_draws": round(draws, 2),
            "total_loans": round(loans, 2),
            "net_capital": round(contributions - draws, 2),
            "events": [
                {
                    "id": e.id,
                    "date": str(e.date),
                    "amount": e.amount,
                    "contributor": e.contributor,
                    "type": e.type.value,
                    "notes": e.notes,
                }
                for e in events
            ],
        }
    finally:
        session.close()


@router.post("/entity/{entity}/capital")
def record_capital(entity: str, body: CapitalEventIn):
    _validate_entity(entity)
    try:
        cap_type = CapitalType[body.type.upper()]
    except KeyError:
        raise HTTPException(400, f"Invalid type '{body.type}'")

    session = get_session(entity)
    try:
        event = Capital(
            date=body.date,
            amount=body.amount,
            contributor=body.contributor,
            type=cap_type,
            notes=body.notes,
        )
        session.add(event)
        session.commit()
        return {"id": event.id, "entity": entity, "amount": body.amount, "type": body.type}
    except Exception as e:
        session.rollback()
        raise HTTPException(500, str(e))
    finally:
        session.close()

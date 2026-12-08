"""
Payroll endpoints — data layer only, no payment processing.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from db.session import get_session, VALID_ENTITIES
from db.schema import Employee, EmployeeType, PayType, EmployeeStatus, PayPeriod, PayPeriodStatus

router = APIRouter()


def _validate_entity(entity: str):
    if entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'")


class EmployeeIn(BaseModel):
    name: str
    type: str = "HUMAN"  # HUMAN | AI_BOT
    role: str
    hire_date: date
    pay_type: str  # SALARY | HOURLY | CONTRACT | AI_USAGE_FEE
    rate: float
    status: str = "ACTIVE"


class PayPeriodIn(BaseModel):
    employee_id: int
    period_start: date
    period_end: date
    gross: float
    deductions: float = 0.0
    payment_method: Optional[str] = None
    notes: Optional[str] = None


@router.get("/entity/{entity}/payroll/employees")
def list_employees(entity: str, status: Optional[str] = None):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        q = session.query(Employee).filter_by(entity=entity)
        if status:
            try:
                q = q.filter_by(status=EmployeeStatus[status.upper()])
            except KeyError:
                raise HTTPException(400, f"Invalid status '{status}'")
        employees = q.all()
        return {
            "entity": entity,
            "employees": [
                {
                    "id": e.id,
                    "name": e.name,
                    "type": e.type.value,
                    "role": e.role,
                    "hire_date": str(e.hire_date),
                    "pay_type": e.pay_type.value,
                    "rate": e.rate,
                    "status": e.status.value,
                }
                for e in employees
            ],
        }
    finally:
        session.close()


@router.post("/entity/{entity}/payroll/employee")
def create_employee(entity: str, body: EmployeeIn):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        emp_type = EmployeeType[body.type.upper()]
        pay_type = PayType[body.pay_type.upper()]
        emp_status = EmployeeStatus[body.status.upper()]
    except KeyError as e:
        raise HTTPException(400, f"Invalid enum value: {e}")

    try:
        emp = Employee(
            name=body.name,
            type=emp_type,
            role=body.role,
            entity=entity,
            hire_date=body.hire_date,
            pay_type=pay_type,
            rate=body.rate,
            status=emp_status,
        )
        session.add(emp)
        session.commit()
        return {"id": emp.id, "name": emp.name, "entity": entity}
    except Exception as e:
        session.rollback()
        raise HTTPException(500, str(e))
    finally:
        session.close()


@router.get("/entity/{entity}/payroll/periods")
def list_pay_periods(
    entity: str,
    employee_id: Optional[int] = None,
    status: Optional[str] = None,
):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        q = session.query(PayPeriod).join(Employee).filter(Employee.entity == entity)
        if employee_id:
            q = q.filter(PayPeriod.employee_id == employee_id)
        if status:
            try:
                q = q.filter(PayPeriod.status == PayPeriodStatus[status.upper()])
            except KeyError:
                raise HTTPException(400, f"Invalid status '{status}'")

        periods = q.order_by(PayPeriod.period_start.desc()).all()
        return {
            "entity": entity,
            "pay_periods": [
                {
                    "id": p.id,
                    "employee_id": p.employee_id,
                    "employee_name": p.employee.name,
                    "period_start": str(p.period_start),
                    "period_end": str(p.period_end),
                    "gross": p.gross,
                    "deductions": p.deductions,
                    "net": p.net,
                    "status": p.status.value,
                    "payment_method": p.payment_method,
                }
                for p in periods
            ],
        }
    finally:
        session.close()


@router.post("/entity/{entity}/payroll/period")
def create_pay_period(entity: str, body: PayPeriodIn):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        # Verify employee belongs to entity
        emp = session.query(Employee).filter_by(id=body.employee_id, entity=entity).first()
        if not emp:
            raise HTTPException(404, f"Employee {body.employee_id} not found in entity {entity}")

        net = body.gross - body.deductions
        period = PayPeriod(
            employee_id=body.employee_id,
            period_start=body.period_start,
            period_end=body.period_end,
            gross=body.gross,
            deductions=body.deductions,
            net=net,
            status=PayPeriodStatus.SCHEDULED,
            payment_method=body.payment_method,
            notes=body.notes,
        )
        session.add(period)
        session.commit()
        return {
            "id": period.id,
            "employee": emp.name,
            "gross": body.gross,
            "net": net,
            "status": "SCHEDULED",
            "note": "Schema only — no payment processing implemented",
        }
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(500, str(e))
    finally:
        session.close()

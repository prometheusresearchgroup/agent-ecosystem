"""
SQLAlchemy models shared across all entities.
Each entity gets its own SQLite file; same schema applied to each.
"""
from datetime import datetime
from enum import Enum as PyEnum

from sqlalchemy import (
    Column, Integer, String, Float, Date, DateTime, Enum, ForeignKey,
    Text, Boolean, CheckConstraint
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class AccountType(PyEnum):
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"
    EQUITY = "EQUITY"
    REVENUE = "REVENUE"
    EXPENSE = "EXPENSE"


class CashDirection(PyEnum):
    IN = "IN"
    OUT = "OUT"


class CapitalType(PyEnum):
    CONTRIBUTION = "CONTRIBUTION"
    DRAW = "DRAW"
    LOAN = "LOAN"


class IntercompanyType(PyEnum):
    REVENUE_SHARE = "REVENUE_SHARE"
    RESOURCE_RENTAL = "RESOURCE_RENTAL"
    LOAN = "LOAN"
    OTHER = "OTHER"


class IntercompanyStatus(PyEnum):
    PENDING = "PENDING"
    PAID = "PAID"


class EmployeeType(PyEnum):
    HUMAN = "HUMAN"
    AI_BOT = "AI_BOT"


class PayType(PyEnum):
    SALARY = "SALARY"
    HOURLY = "HOURLY"
    CONTRACT = "CONTRACT"
    AI_USAGE_FEE = "AI_USAGE_FEE"


class EmployeeStatus(PyEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class PayPeriodStatus(PyEnum):
    SCHEDULED = "SCHEDULED"
    PAID = "PAID"
    VOID = "VOID"


class Account(Base):
    __tablename__ = "accounts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    code = Column(String(20), nullable=True)  # e.g. "1000", "4100"
    type = Column(Enum(AccountType), nullable=False)
    parent_id = Column(Integer, ForeignKey("accounts.id"), nullable=True)
    entity = Column(String(100), nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    parent = relationship("Account", remote_side=[id], backref="children")
    journal_lines = relationship("JournalLine", back_populates="account")
    budgets = relationship("Budget", back_populates="account")


class JournalEntry(Base):
    __tablename__ = "journal_entries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(Date, nullable=False)
    description = Column(String(500), nullable=False)
    reference = Column(String(100), nullable=True)
    created_by = Column(String(100), nullable=False, default="system")
    created_at = Column(DateTime, default=datetime.utcnow)

    lines = relationship("JournalLine", back_populates="entry", cascade="all, delete-orphan")


class JournalLine(Base):
    __tablename__ = "journal_lines"

    id = Column(Integer, primary_key=True, autoincrement=True)
    entry_id = Column(Integer, ForeignKey("journal_entries.id"), nullable=False)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    debit = Column(Float, default=0.0)
    credit = Column(Float, default=0.0)
    memo = Column(String(255), nullable=True)

    entry = relationship("JournalEntry", back_populates="lines")
    account = relationship("Account", back_populates="journal_lines")
    cash_event = relationship("CashEvent", back_populates="journal_line", uselist=False)

    __table_args__ = (
        CheckConstraint("debit >= 0", name="ck_debit_nonneg"),
        CheckConstraint("credit >= 0", name="ck_credit_nonneg"),
        CheckConstraint("NOT (debit > 0 AND credit > 0)", name="ck_not_both"),
    )


class CashEvent(Base):
    """Cash basis layer — subset of journal lines where cash actually moved."""
    __tablename__ = "cash_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    journal_line_id = Column(Integer, ForeignKey("journal_lines.id"), nullable=False)
    cash_date = Column(Date, nullable=False)
    amount = Column(Float, nullable=False)
    direction = Column(Enum(CashDirection), nullable=False)
    category = Column(String(100), nullable=True)
    tags = Column(String(500), nullable=True)  # JSON array stored as string

    journal_line = relationship("JournalLine", back_populates="cash_event")


class Capital(Base):
    __tablename__ = "capital"

    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(Date, nullable=False)
    amount = Column(Float, nullable=False)
    contributor = Column(String(255), nullable=False)
    type = Column(Enum(CapitalType), nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class IntercompanyTransaction(Base):
    __tablename__ = "intercompany"

    id = Column(Integer, primary_key=True, autoincrement=True)
    from_entity = Column(String(100), nullable=False)
    to_entity = Column(String(100), nullable=False)
    date = Column(Date, nullable=False)
    amount = Column(Float, nullable=False)
    description = Column(String(500), nullable=False)
    type = Column(Enum(IntercompanyType), nullable=False)
    status = Column(Enum(IntercompanyStatus), default=IntercompanyStatus.PENDING)
    created_at = Column(DateTime, default=datetime.utcnow)


class CryptoHolding(Base):
    """Market App entity only."""
    __tablename__ = "crypto_holdings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    asset = Column(String(20), nullable=False)  # SOL, USDC, etc.
    quantity = Column(Float, nullable=False)
    cost_basis_usd = Column(Float, nullable=False)
    acquired_date = Column(Date, nullable=False)
    source = Column(String(50), nullable=False)  # TRADE, YIELD, CONTRIBUTION
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Employee(Base):
    __tablename__ = "employees"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    type = Column(Enum(EmployeeType), nullable=False)
    role = Column(String(255), nullable=False)
    entity = Column(String(100), nullable=False)
    hire_date = Column(Date, nullable=False)
    pay_type = Column(Enum(PayType), nullable=False)
    rate = Column(Float, nullable=False)  # annual salary or hourly rate
    status = Column(Enum(EmployeeStatus), default=EmployeeStatus.ACTIVE)
    created_at = Column(DateTime, default=datetime.utcnow)

    pay_periods = relationship("PayPeriod", back_populates="employee")


class PayPeriod(Base):
    __tablename__ = "pay_periods"

    id = Column(Integer, primary_key=True, autoincrement=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    gross = Column(Float, nullable=False)
    deductions = Column(Float, default=0.0)
    net = Column(Float, nullable=False)
    status = Column(Enum(PayPeriodStatus), default=PayPeriodStatus.SCHEDULED)
    payment_method = Column(String(100), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    employee = relationship("Employee", back_populates="pay_periods")


class Budget(Base):
    __tablename__ = "budgets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    amount = Column(Float, nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    account = relationship("Account", back_populates="budgets")


class AuditLog(Base):
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    table_name = Column(String(100), nullable=False)
    record_id = Column(Integer, nullable=False)
    action = Column(String(20), nullable=False)  # CREATE, UPDATE, DELETE
    actor = Column(String(100), nullable=False)
    details = Column(Text, nullable=True)  # JSON snapshot
    created_at = Column(DateTime, default=datetime.utcnow)

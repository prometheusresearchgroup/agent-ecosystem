"""
Per-entity database routing.
Each entity gets its own SQLite file for strict legal separation.
"""
import os
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from db.schema import Base

BASE_DIR = Path(__file__).parent.parent / "data"
BASE_DIR.mkdir(exist_ok=True)

ENTITY_DB_MAP = {
    "wiggleworm": "wiggleworm.db",
    "dengjen": "dengjen.db",
    "lizard_brain": "lizard_brain.db",
    "basement_productions": "basement_productions.db",
    "market_app": "market_app.db",
}

VALID_ENTITIES = set(ENTITY_DB_MAP.keys())

_engines: dict = {}
_session_factories: dict = {}


def _get_engine(entity: str):
    if entity not in _engines:
        db_path = BASE_DIR / ENTITY_DB_MAP[entity]
        engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
            echo=False,
        )
        Base.metadata.create_all(engine)
        _engines[entity] = engine
    return _engines[entity]


def _get_session_factory(entity: str):
    if entity not in _session_factories:
        engine = _get_engine(entity)
        _session_factories[entity] = sessionmaker(
            autocommit=False, autoflush=False, bind=engine
        )
    return _session_factories[entity]


def get_session(entity: str) -> Session:
    """Return a new SQLAlchemy session for the given entity."""
    if entity not in VALID_ENTITIES:
        raise ValueError(f"Unknown entity '{entity}'. Valid: {sorted(VALID_ENTITIES)}")
    factory = _get_session_factory(entity)
    return factory()


def init_all_databases():
    """Ensure all entity databases exist and schemas are applied."""
    for entity in VALID_ENTITIES:
        _get_engine(entity)
    return {"initialized": sorted(VALID_ENTITIES)}


def seed_chart_of_accounts(entity: str):
    """Seed a standard chart of accounts for a new entity."""
    from db.schema import Account, AccountType
    from datetime import datetime

    default_accounts = [
        # Assets
        ("1000", "Cash and Cash Equivalents", AccountType.ASSET, None),
        ("1100", "Accounts Receivable", AccountType.ASSET, None),
        ("1200", "Crypto Holdings", AccountType.ASSET, None),
        ("1300", "Prepaid Expenses", AccountType.ASSET, None),
        # Liabilities
        ("2000", "Accounts Payable", AccountType.LIABILITY, None),
        ("2100", "Inter-company Payable", AccountType.LIABILITY, None),
        ("2200", "Accrued Liabilities", AccountType.LIABILITY, None),
        # Equity
        ("3000", "Owner's Capital", AccountType.EQUITY, None),
        ("3100", "Retained Earnings", AccountType.EQUITY, None),
        ("3200", "Owner's Draw", AccountType.EQUITY, None),
        # Revenue
        ("4000", "Revenue", AccountType.REVENUE, None),
        ("4100", "Inter-company Revenue", AccountType.REVENUE, None),
        ("4200", "Trading Revenue", AccountType.REVENUE, None),
        # Expenses
        ("5000", "Operating Expenses", AccountType.EXPENSE, None),
        ("5100", "Software & Subscriptions", AccountType.EXPENSE, None),
        ("5200", "Professional Services", AccountType.EXPENSE, None),
        ("5300", "AI Usage Fees", AccountType.EXPENSE, None),
        ("5400", "Marketing & Advertising", AccountType.EXPENSE, None),
        ("5500", "Inter-company Expense", AccountType.EXPENSE, None),
        ("5600", "Payroll", AccountType.EXPENSE, None),
        ("5700", "Revenue Share Expense (20% to Parent)", AccountType.EXPENSE, None),
        ("5800", "Miscellaneous Expense", AccountType.EXPENSE, None),
    ]

    session = get_session(entity)
    try:
        existing = session.query(Account).count()
        if existing > 0:
            return {"skipped": True, "reason": "accounts already seeded"}

        accounts = []
        for code, name, acct_type, parent_id in default_accounts:
            acct = Account(
                code=code,
                name=name,
                type=acct_type,
                parent_id=parent_id,
                entity=entity,
            )
            accounts.append(acct)
        session.add_all(accounts)
        session.commit()
        return {"seeded": len(accounts), "entity": entity}
    finally:
        session.close()

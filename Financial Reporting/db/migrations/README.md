# Alembic Migrations

SQLite auto-migration is handled via `Base.metadata.create_all()` on startup.

For schema changes requiring data migration, use Alembic:

```bash
pip install alembic
alembic init migrations
# Edit alembic.ini to point at the entity DB
alembic revision --autogenerate -m "description"
alembic upgrade head
```

Each entity DB must be migrated separately.

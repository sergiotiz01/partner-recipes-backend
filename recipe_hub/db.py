from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Engine,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    TypeDecorator,
    UniqueConstraint,
    create_engine,
    event,
)


class UTCDateTime(TypeDecorator):
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetimes are not allowed")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect):
        return None if value is None else value.replace(tzinfo=timezone.utc)


metadata = MetaData()

recipes = Table(
    "recipes",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("partner", String(50), nullable=False),
    Column("external_id", String(200), nullable=False),
    Column("kind", String(20), nullable=False),
    Column("title", String(500), nullable=False),
    Column("modified_at", UTCDateTime, nullable=False),
    Column("synced_at", UTCDateTime, nullable=False),
    Column("data", JSON, nullable=False),
    UniqueConstraint("partner", "external_id"),
)
Index("ix_recipes_modified_at", recipes.c.modified_at)

partner_api_usage = Table(
    "partner_api_usage",
    metadata,
    Column("partner", String(50), primary_key=True),
    Column("period", String(7), primary_key=True),
    Column("calls", Integer, nullable=False),
)

sync_runs = Table(
    "sync_runs",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("partner", String(50), nullable=False),
    Column("started_at", UTCDateTime, nullable=False),
    Column("finished_at", UTCDateTime, nullable=False),
    Column("status", String(20), nullable=False),
    Column("api_calls", Integer, nullable=False),
    Column("counts", JSON, nullable=False),
    Column("errors", JSON, nullable=False),
)
Index("ix_sync_runs_partner_started", sync_runs.c.partner, sync_runs.c.started_at)


def make_engine(database_url: str, iam_auth: bool = False) -> Engine:
    if database_url.startswith("sqlite:///"):
        from pathlib import Path

        db_path = database_url.removeprefix("sqlite:///")
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(database_url, pool_pre_ping=True)
    if iam_auth:
        use_iam_auth_tokens(engine, _rds_token_provider())
    return engine


def use_iam_auth_tokens(engine: Engine, make_token: Callable[[str, int, str], str]) -> None:
    @event.listens_for(engine, "do_connect")
    def _inject_token(dialect, conn_rec, cargs, cparams):
        url = engine.url
        cparams["password"] = make_token(url.host, url.port or 5432, url.username)
        cparams.setdefault("sslmode", "require")


def _rds_token_provider() -> Callable[[str, int, str], str]:
    import boto3

    rds = boto3.client("rds")
    return lambda host, port, user: rds.generate_db_auth_token(DBHostname=host, Port=port, DBUsername=user)


def init_db(engine: Engine) -> None:
    metadata.create_all(engine)

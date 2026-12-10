from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import Engine, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from recipe_hub.db import partner_api_usage, recipes, sync_runs
from recipe_hub.models import Recipe


@dataclass
class StoredRecipe:
    recipe: Recipe
    synced_at: datetime


class RecipeRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def get_versions(self, partner: str) -> dict[str, datetime]:
        query = select(recipes.c.external_id, recipes.c.modified_at).where(recipes.c.partner == partner)
        with self.engine.connect() as conn:
            return {row.external_id: row.modified_at for row in conn.execute(query)}

    def upsert(self, recipe: Recipe, synced_at: datetime) -> None:
        values = {
            "kind": recipe.kind,
            "title": recipe.title,
            "modified_at": recipe.modified_at,
            "synced_at": synced_at,
            "data": recipe.model_dump(mode="json", exclude=_NO_SOURCE_URLS),
        }
        key = (recipes.c.partner == recipe.partner) & (recipes.c.external_id == recipe.external_id)
        with self.engine.begin() as conn:
            updated = conn.execute(update(recipes).where(key).values(**values)).rowcount
            if not updated:
                conn.execute(insert(recipes).values(partner=recipe.partner, external_id=recipe.external_id, **values))

    def delete(self, partner: str, external_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                delete(recipes).where((recipes.c.partner == partner) & (recipes.c.external_id == external_id))
            )

    def get(self, partner: str, external_id: str) -> StoredRecipe | None:
        query = select(recipes.c.data, recipes.c.synced_at).where(
            (recipes.c.partner == partner) & (recipes.c.external_id == external_id)
        )
        with self.engine.connect() as conn:
            row = conn.execute(query).first()
        return None if row is None else StoredRecipe(Recipe.model_validate(row.data), row.synced_at)

    def list_page(self, limit: int, offset: int) -> tuple[list[StoredRecipe], int]:
        query = (
            select(recipes.c.data, recipes.c.synced_at)
            .order_by(recipes.c.modified_at.desc(), recipes.c.id)
            .limit(limit)
            .offset(offset)
        )
        with self.engine.connect() as conn:
            rows = conn.execute(query).all()
            total = conn.execute(select(func.count()).select_from(recipes)).scalar_one()
        return [StoredRecipe(Recipe.model_validate(r.data), r.synced_at) for r in rows], total

    def get_usage(self, partner: str, period: str) -> int:
        query = select(partner_api_usage.c.calls).where(
            (partner_api_usage.c.partner == partner) & (partner_api_usage.c.period == period)
        )
        with self.engine.connect() as conn:
            return conn.execute(query).scalar() or 0

    def try_increment_usage(self, partner: str, period: str, limit: int) -> bool:
        key = (partner_api_usage.c.partner == partner) & (partner_api_usage.c.period == period)
        below_limit = partner_api_usage.c.calls < limit
        for _ in range(2):
            try:
                with self.engine.begin() as conn:
                    updated = conn.execute(
                        update(partner_api_usage).where(key & below_limit).values(calls=partner_api_usage.c.calls + 1)
                    ).rowcount
                    if updated:
                        return True
                    if limit < 1 or conn.execute(select(partner_api_usage.c.calls).where(key)).first():
                        return False
                    conn.execute(insert(partner_api_usage).values(partner=partner, period=period, calls=1))
                    return True
            except IntegrityError:
                continue
        return False

    def record_sync_run(self, **values) -> None:
        with self.engine.begin() as conn:
            conn.execute(insert(sync_runs).values(**values))

    def recent_sync_runs(self, limit: int = 10) -> list[dict]:
        query = select(sync_runs).order_by(sync_runs.c.started_at.desc(), sync_runs.c.id.desc()).limit(limit)
        with self.engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(query)]

    def last_successful_sync(self) -> dict[str, datetime]:
        query = (
            select(sync_runs.c.partner, func.max(sync_runs.c.finished_at).label("finished_at"))
            .where(sync_runs.c.status == "success")
            .group_by(sync_runs.c.partner)
        )
        with self.engine.connect() as conn:
            rows = conn.execute(query).all()
        return {r.partner: _as_utc(r.finished_at) for r in rows}


_NO_SOURCE_URLS = {
    "photos": {"__all__": {"source_url"}},
    "attachments": {"__all__": {"source_url"}},
    "steps": {"__all__": {"image": {"source_url"}}},
}


def _as_utc(value) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

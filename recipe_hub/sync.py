import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from pydantic import ValidationError

from recipe_hub.media import MediaStore, guess_content_type, media_key, recipe_prefix, version_prefix
from recipe_hub.models import ListingEntry, Recipe
from recipe_hub.partner_client import BudgetExceeded, PartnerAPIError, PartnerClient
from recipe_hub.partners.base import ListingError, PartnerAdapter
from recipe_hub.repository import RecipeRepository

log = logging.getLogger(__name__)


@dataclass
class SyncReport:
    partner: str
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    status: str = "success"
    counts: Counter = field(default_factory=Counter)
    errors: list[dict] = field(default_factory=list)

    def error(self, where: str, exc: Exception | str, external_id: str | None = None) -> None:
        message = _describe(exc)
        self.errors.append({"stage": where, "external_id": external_id, "error": message})
        log.error("partner=%s stage=%s external_id=%s error=%s", self.partner, where, external_id, message)


class SyncService:
    def __init__(
        self,
        repo: RecipeRepository,
        media: MediaStore,
        removal_guard_fraction: float = 0.5,
        removal_guard_min_catalog: int = 10,
    ):
        self.repo = repo
        self.media = media
        self.removal_guard_fraction = removal_guard_fraction
        self.removal_guard_min_catalog = removal_guard_min_catalog

    def sync_partner(
        self, adapter: PartnerAdapter, client: PartnerClient, allow_mass_removal: bool = False
    ) -> SyncReport:
        report = SyncReport(partner=adapter.name)
        log.info("partner=%s sync started (run allowance %d calls)", adapter.name, client.budget.run_allowance)
        try:
            self._sync(adapter, client, report, allow_mass_removal)
        except Exception as exc:
            log.exception("partner=%s sync aborted by unexpected error", adapter.name)
            report.status = "failed"
            report.error("unexpected", exc)
        self._record(report, client)
        return report

    def _sync(self, adapter, client, report: SyncReport, allow_mass_removal: bool) -> None:
        try:
            listing = _dedupe(adapter.list_recipes(client))
        except (PartnerAPIError, ValidationError, ListingError, BudgetExceeded) as exc:
            report.status = "failed"
            report.error("listing", exc)
            return
        stored = self.repo.get_versions(adapter.name)
        published = {e.external_id: e for e in listing if e.publishable}
        report.counts.update(listed=len(listing), published=len(published))

        to_remove = sorted(stored.keys() - published.keys())
        if self._removal_guard_trips(len(to_remove), len(stored), len(published)) and not allow_mass_removal:
            report.status = "partial"
            report.error(
                "removal",
                f"refusing to remove {len(to_remove)} of {len(stored)} recipes in one run; "
                "verify the partner listing, then re-run with --allow-mass-removal",
            )
        else:
            for external_id in to_remove:
                self.repo.delete(adapter.name, external_id)
                self.media.delete_prefix(recipe_prefix(adapter.name, external_id))
                report.counts["removed"] += 1
                log.info("partner=%s external_id=%s removed", adapter.name, external_id)

        to_fetch = sorted(
            (e for e in published.values() if stored.get(e.external_id) != e.modified_at),
            key=lambda e: e.modified_at,
            reverse=True,
        )
        report.counts["unchanged"] = len(published) - len(to_fetch)
        for position, entry in enumerate(to_fetch):
            try:
                recipe = adapter.fetch_recipe(client, entry.external_id)
                self._store(recipe, client, previous_version=stored.get(entry.external_id))
            except BudgetExceeded as exc:
                report.status = "partial"
                report.counts["deferred"] = len(to_fetch) - position
                report.error("budget", f"{exc}; {len(to_fetch) - position} recipes deferred to the next run")
                return
            except Exception as exc:
                if not isinstance(exc, (PartnerAPIError, ValidationError, ValueError)):
                    log.exception("partner=%s external_id=%s unexpected error", adapter.name, entry.external_id)
                report.status = "partial"
                report.counts["failed"] += 1
                report.error("recipe", exc, entry.external_id)
            else:
                outcome = "updated" if entry.external_id in stored else "created"
                report.counts[outcome] += 1
                log.info("partner=%s external_id=%s %s", adapter.name, entry.external_id, outcome)

    def _store(self, recipe: Recipe, client: PartnerClient, previous_version: datetime | None) -> None:
        prefix = version_prefix(recipe.partner, recipe.external_id, _version(recipe.modified_at))
        for index, media_file in enumerate(recipe.media_files()):
            data, reported_type = client.get_bytes(media_file.source_url)
            media_file.content_type = guess_content_type(media_file.filename, reported_type)
            media_file.storage_key = media_key(prefix, index, media_file.filename)
            self.media.put(media_file.storage_key, data, media_file.content_type)

        self.repo.upsert(recipe, synced_at=datetime.now(timezone.utc))

        if previous_version is not None:
            old_prefix = version_prefix(recipe.partner, recipe.external_id, _version(previous_version))
            if old_prefix != prefix:
                self.media.delete_prefix(old_prefix)

    def _removal_guard_trips(self, removing: int, stored: int, published: int) -> bool:
        if stored and not published:
            return True
        return stored >= self.removal_guard_min_catalog and removing > stored * self.removal_guard_fraction

    def _record(self, report: SyncReport, client: PartnerClient) -> None:
        finished_at = datetime.now(timezone.utc)
        self.repo.record_sync_run(
            partner=report.partner,
            started_at=report.started_at,
            finished_at=finished_at,
            status=report.status,
            api_calls=client.budget.used,
            counts=dict(report.counts),
            errors=report.errors,
        )
        log.info(
            "partner=%s sync finished status=%s api_calls=%d counts=%s errors=%d",
            report.partner, report.status, client.budget.used, dict(report.counts), len(report.errors),
        )


def _dedupe(entries) -> list[ListingEntry]:
    newest: dict[str, ListingEntry] = {}
    for entry in entries:
        current = newest.get(entry.external_id)
        if current is None or entry.modified_at > current.modified_at:
            newest[entry.external_id] = entry
    return list(newest.values())


def _version(modified_at: datetime) -> str:
    return modified_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _describe(exc: Exception | str) -> str:
    if isinstance(exc, str):
        return exc
    if isinstance(exc, ValidationError):
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['msg']}" for e in exc.errors()[:5])
        return f"unexpected response shape ({exc.error_count()} problems): {problems}"
    return f"{type(exc).__name__}: {exc}"

import argparse
import json
import logging

import httpx

from recipe_hub.config import Settings, get_settings
from recipe_hub.db import init_db, make_engine
from recipe_hub.media import MediaStore, make_media_store
from recipe_hub.partner_client import CallBudget, PartnerClient
from recipe_hub.partners import PARTNERS
from recipe_hub.repository import RecipeRepository
from recipe_hub.sync import SyncReport, SyncService


def run_sync(
    settings: Settings,
    repo: RecipeRepository,
    media: MediaStore,
    partners: list[str],
    allow_mass_removal: bool = False,
) -> list[SyncReport]:
    service = SyncService(repo, media, settings.removal_guard_fraction, settings.removal_guard_min_catalog)
    reports = []
    for name in partners:
        partner_settings = settings.partner(name)
        with _partner_http(partner_settings, settings) as http:
            client = PartnerClient(
                http,
                CallBudget(repo, name, partner_settings.monthly_call_limit),
                max_attempts=settings.http_max_attempts,
                retry_backoff_seconds=settings.http_retry_backoff_seconds,
            )
            reports.append(service.sync_partner(PARTNERS[name], client, allow_mass_removal))
    return reports


def _partner_http(partner_settings, settings: Settings) -> httpx.Client:
    return httpx.Client(base_url=partner_settings.base_url, timeout=settings.http_timeout_seconds,
                        follow_redirects=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="recipe_hub")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="create database tables")
    sync = sub.add_parser("sync", help="sync recipes from partners (the scheduled job)")
    sync.add_argument("--partner", choices=sorted(PARTNERS), action="append",
                      help="limit to one partner (repeatable)")
    sync.add_argument("--allow-mass-removal", action="store_true",
                      help="override the mass-removal safety guard after verifying the partner listing")
    status = sub.add_parser("status", help="show recent sync runs and API usage")
    status.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = get_settings()
    engine = make_engine(settings.database_url, settings.database_iam_auth)
    init_db(engine)
    repo = RecipeRepository(engine)

    if args.command == "init-db":
        print("database ready")
        return 0

    if args.command == "sync":
        reports = run_sync(settings, repo, make_media_store(settings), args.partner or sorted(PARTNERS),
                           args.allow_mass_removal)
        for r in reports:
            print(json.dumps({"partner": r.partner, "status": r.status, "counts": dict(r.counts),
                              "errors": r.errors}, indent=2))
        return 0 if all(r.status == "success" for r in reports) else 1

    if args.command == "status":
        for run in repo.recent_sync_runs(args.limit):
            print(json.dumps(run, default=str))
        for name in sorted(PARTNERS):
            budget = CallBudget(repo, name, settings.partner(name).monthly_call_limit)
            used = repo.get_usage(name, budget.period)
            print(f"{name}: {used}/{budget.monthly_limit} calls used in {budget.period}; "
                  f"today's allowance {budget.run_allowance}")
        return 0
    return 2


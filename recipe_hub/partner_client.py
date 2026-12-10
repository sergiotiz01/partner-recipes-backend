import calendar
import logging
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from recipe_hub.repository import RecipeRepository

log = logging.getLogger(__name__)


class PartnerAPIError(Exception):
    pass


class BudgetExceeded(Exception):
    pass


class CallBudget:
    def __init__(self, repo: RecipeRepository, partner: str, monthly_limit: int, now: datetime | None = None):
        self.repo = repo
        self.partner = partner
        self.monthly_limit = monthly_limit
        now = now or datetime.now(timezone.utc)
        self.period = now.strftime("%Y-%m")
        days_in_month = calendar.monthrange(now.year, now.month)[1]
        days_left = days_in_month - now.day + 1
        remaining = max(0, monthly_limit - repo.get_usage(partner, self.period))
        self.run_allowance = remaining // days_left
        self.used = 0

    def charge(self) -> None:
        if self.used >= self.run_allowance:
            raise BudgetExceeded(
                f"{self.partner}: run allowance of {self.run_allowance} calls used up "
                f"(monthly limit {self.monthly_limit}, period {self.period})"
            )
        if not self.repo.try_increment_usage(self.partner, self.period, self.monthly_limit):
            raise BudgetExceeded(f"{self.partner}: monthly limit of {self.monthly_limit} calls reached ({self.period})")
        self.used += 1


class PartnerClient:
    RETRYABLE_STATUS = {429, 500, 502, 503, 504}

    def __init__(
        self,
        http: httpx.Client,
        budget: CallBudget,
        max_attempts: int = 3,
        retry_backoff_seconds: float = 2.0,
    ):
        self.http = http
        self.budget = budget
        hooks = http.event_hooks
        hooks["request"] = [*hooks.get("request", []), self._charge_for_request]
        http.event_hooks = hooks
        self.max_attempts = max_attempts
        self.retry_backoff_seconds = retry_backoff_seconds

    def _charge_for_request(self, request: httpx.Request) -> None:
        self.budget.charge()

    def get_json(self, url: str, params: dict | None = None) -> object:
        response = self._get(url, params)
        try:
            return response.json()
        except ValueError as exc:
            raise PartnerAPIError(f"GET {_safe_url(response.request.url)}: response is not JSON") from exc

    def get_bytes(self, url: str) -> tuple[bytes, str | None]:
        response = self._get(url)
        content_type = response.headers.get("content-type")
        return response.content, content_type.split(";")[0].strip() if content_type else None

    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        last_error = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.http.get(url, params=params)
            except httpx.TransportError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code < 400:
                    return response
                last_error = f"HTTP {response.status_code}"
                if response.status_code not in self.RETRYABLE_STATUS:
                    break
            log.warning("partner=%s GET %s failed (%s), attempt %d/%d",
                        self.budget.partner, _safe_url(url), last_error, attempt, self.max_attempts)
            if attempt < self.max_attempts:
                time.sleep(self.retry_backoff_seconds * attempt)
        raise PartnerAPIError(f"GET {_safe_url(url)}: {last_error}")


def _safe_url(url) -> str:
    parts = urlsplit(str(url))
    return f"{parts.scheme}://{parts.netloc}{parts.path}" if parts.netloc else parts.path

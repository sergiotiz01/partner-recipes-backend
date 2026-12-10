from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class PartnerSettings(BaseModel):
    base_url: str
    monthly_call_limit: int


PARTNER_DEFAULTS = {
    "partner_a": {"base_url": "http://localhost:9000/partner-a", "monthly_call_limit": 10_000},
    "partner_b": {"base_url": "http://localhost:9000/partner-b", "monthly_call_limit": 10_000},
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_nested_delimiter="__", extra="ignore")

    database_url: str = "sqlite:///./data/recipes.db"
    database_iam_auth: bool = False

    media_store: Literal["local", "s3"] = "local"
    media_local_dir: str = "./data/media"
    media_s3_bucket: str = ""
    media_s3_prefix: str = "recipe-media/"
    media_url_ttl_seconds: int = 3600

    cors_allow_origins: list[str] = ["*"]

    partner_a: PartnerSettings
    partner_b: PartnerSettings

    http_timeout_seconds: float = 15.0
    http_max_attempts: int = 3
    http_retry_backoff_seconds: float = 2.0

    removal_guard_fraction: float = 0.5
    removal_guard_min_catalog: int = 10

    @model_validator(mode="before")
    @classmethod
    def _merge_partner_defaults(cls, data: dict) -> dict:
        for name, defaults in PARTNER_DEFAULTS.items():
            value = data.get(name)
            if value is None or isinstance(value, dict):
                data[name] = {**defaults, **(value or {})}
        return data

    def partner(self, name: str) -> PartnerSettings:
        return getattr(self, name)


@lru_cache
def get_settings() -> Settings:
    return Settings()

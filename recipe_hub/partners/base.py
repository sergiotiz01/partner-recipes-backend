from collections.abc import Iterator
from posixpath import basename
from typing import Protocol
from urllib.parse import urlsplit

from recipe_hub.models import ListingEntry, Recipe
from recipe_hub.partner_client import PartnerClient


class ListingError(Exception):
    pass


class PartnerAdapter(Protocol):
    name: str

    def list_recipes(self, client: PartnerClient) -> Iterator[ListingEntry]:
        ...

    def fetch_recipe(self, client: PartnerClient, external_id: str) -> Recipe:
        ...


def filename_from_url(url: str) -> str:
    return basename(urlsplit(url).path) or "file"

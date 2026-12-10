from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class MediaFile(BaseModel):
    filename: str
    source_url: str | None = None
    storage_key: str | None = None
    content_type: str | None = None


class Ingredient(BaseModel):
    item: str
    quantity: str | None = None


class Step(BaseModel):
    text: str
    image: MediaFile | None = None


class Recipe(BaseModel):
    partner: str
    external_id: str
    kind: Literal["recipe", "document"]
    modified_at: datetime
    title: str
    summary: str | None = None
    ingredients: list[Ingredient] = []
    steps: list[Step] = []
    photos: list[MediaFile] = []
    attachments: list[MediaFile] = []

    @property
    def public_id(self) -> str:
        return make_public_id(self.partner, self.external_id)

    def media_files(self) -> list[MediaFile]:
        step_images = [s.image for s in self.steps if s.image is not None]
        return [*self.photos, *step_images, *self.attachments]


class ListingEntry(BaseModel):
    external_id: str
    modified_at: datetime
    publishable: bool = True


def make_public_id(partner: str, external_id: str) -> str:
    return f"{partner}:{external_id}"


def parse_public_id(public_id: str) -> tuple[str, str]:
    partner, sep, external_id = public_id.partition(":")
    if not sep or not partner or not external_id:
        raise ValueError(f"invalid recipe id {public_id!r}")
    return partner, external_id

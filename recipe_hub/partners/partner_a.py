from collections.abc import Iterator
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter

from recipe_hub.models import Ingredient, ListingEntry, MediaFile, Recipe, Step
from recipe_hub.partner_client import PartnerClient
from recipe_hub.partners.base import ListingError, filename_from_url


class _ListItem(BaseModel):
    id: str
    type: str
    modified_at: AwareDatetime


class _ListPage(BaseModel):
    page: int
    next_page: int | None
    items: list[_ListItem]


class _Ingredient(BaseModel):
    quantity: str
    item: str


class _Card(BaseModel):
    id: str
    type: Literal["card"]
    modified_at: AwareDatetime
    name: str
    ingredients: list[_Ingredient]
    steps: list[str]
    photo_urls: list[str] = []


class _Attachment(BaseModel):
    filename: str
    url: str


class _Document(BaseModel):
    id: str
    type: Literal["document"]
    modified_at: AwareDatetime
    title: str
    summary: str | None = None
    attachment: _Attachment


_Detail = TypeAdapter(Annotated[_Card | _Document, Field(discriminator="type")])


class PartnerA:
    name = "partner_a"

    def list_recipes(self, client: PartnerClient) -> Iterator[ListingEntry]:
        page_number = 1
        while True:
            page = _ListPage.model_validate(client.get_json("/recipes", params={"page": page_number}))
            for item in page.items:
                yield ListingEntry(external_id=item.id, modified_at=item.modified_at)
            if page.next_page is None:
                return
            if page.next_page <= page_number:
                raise ListingError(f"next_page {page.next_page} does not advance past page {page_number}")
            page_number = page.next_page

    def fetch_recipe(self, client: PartnerClient, external_id: str) -> Recipe:
        detail = _Detail.validate_python(client.get_json(f"/recipes/{quote(external_id, safe='')}"))
        if detail.id != external_id:
            raise ValueError(f"requested recipe {external_id!r} but partner returned {detail.id!r}")

        if isinstance(detail, _Card):
            return Recipe(
                partner=self.name,
                external_id=detail.id,
                kind="recipe",
                modified_at=detail.modified_at,
                title=detail.name,
                ingredients=[Ingredient(item=i.item, quantity=i.quantity) for i in detail.ingredients],
                steps=[Step(text=s) for s in detail.steps],
                photos=[MediaFile(filename=filename_from_url(u), source_url=u) for u in detail.photo_urls],
            )
        return Recipe(
            partner=self.name,
            external_id=detail.id,
            kind="document",
            modified_at=detail.modified_at,
            title=detail.title,
            summary=detail.summary,
            attachments=[MediaFile(filename=detail.attachment.filename, source_url=detail.attachment.url)],
        )

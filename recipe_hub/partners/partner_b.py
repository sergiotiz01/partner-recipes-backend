from collections.abc import Iterator
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter

from recipe_hub.models import Ingredient, ListingEntry, MediaFile, Recipe, Step
from recipe_hub.partner_client import PartnerClient
from recipe_hub.partners.base import ListingError, filename_from_url


class _ListItem(BaseModel):
    recipe_id: int
    kind: str
    updated: AwareDatetime
    status: str


class _ListPage(BaseModel):
    data: list[_ListItem]
    cursor: str | None = None


class _Instruction(BaseModel):
    text: str
    image: str | None = None


class _Recipe(BaseModel):
    recipe_id: int
    kind: Literal["recipe"]
    updated: AwareDatetime
    status: str
    headline: str
    ingredients: list[str]
    instructions: list[_Instruction]


class _File(BaseModel):
    name: str
    link: str


class _Pdf(BaseModel):
    recipe_id: int
    kind: Literal["pdf"]
    updated: AwareDatetime
    status: str
    headline: str
    files: list[_File]


_Detail = TypeAdapter(Annotated[_Recipe | _Pdf, Field(discriminator="kind")])

PUBLISHED = "published"


class PartnerB:
    name = "partner_b"

    def list_recipes(self, client: PartnerClient) -> Iterator[ListingEntry]:
        cursor = ""
        seen_cursors: set[str] = set()
        while True:
            page = _ListPage.model_validate(client.get_json("/v2/recipes", params={"cursor": cursor}))
            for item in page.data:
                yield ListingEntry(
                    external_id=str(item.recipe_id),
                    modified_at=item.updated,
                    publishable=item.status == PUBLISHED,
                )
            if not page.cursor or not page.data:
                return
            if page.cursor in seen_cursors:
                raise ListingError(f"cursor {page.cursor!r} repeated; listing would loop forever")
            seen_cursors.add(page.cursor)
            cursor = page.cursor

    def fetch_recipe(self, client: PartnerClient, external_id: str) -> Recipe:
        detail = _Detail.validate_python(client.get_json(f"/v2/recipes/{quote(external_id, safe='')}"))
        if str(detail.recipe_id) != external_id:
            raise ValueError(f"requested recipe {external_id!r} but partner returned {detail.recipe_id!r}")
        if detail.status != PUBLISHED:
            raise ValueError(f"recipe status is {detail.status!r}, not {PUBLISHED!r}")

        if isinstance(detail, _Recipe):
            return Recipe(
                partner=self.name,
                external_id=external_id,
                kind="recipe",
                modified_at=detail.updated,
                title=detail.headline,
                ingredients=[Ingredient(item=text) for text in detail.ingredients],
                steps=[
                    Step(
                        text=i.text,
                        image=MediaFile(filename=filename_from_url(i.image), source_url=i.image) if i.image else None,
                    )
                    for i in detail.instructions
                ],
            )
        return Recipe(
            partner=self.name,
            external_id=external_id,
            kind="document",
            modified_at=detail.updated,
            title=detail.headline,
            attachments=[MediaFile(filename=f.name, source_url=f.link) for f in detail.files],
        )

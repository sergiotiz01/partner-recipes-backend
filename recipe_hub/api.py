from datetime import datetime
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import Engine

from recipe_hub.config import get_settings
from recipe_hub.db import make_engine
from recipe_hub.media import LocalMediaStore, MediaStore, make_media_store
from recipe_hub.models import MediaFile, Recipe, parse_public_id
from recipe_hub.partners import PARTNERS
from recipe_hub.repository import RecipeRepository, StoredRecipe


class MediaOut(BaseModel):
    filename: str
    content_type: str | None
    url: str


class IngredientOut(BaseModel):
    item: str
    quantity: str | None


class StepOut(BaseModel):
    text: str
    image: MediaOut | None


class RecipeSummaryOut(BaseModel):
    id: str
    partner: str
    kind: Literal["recipe", "document"]
    title: str
    summary: str | None
    thumbnail: MediaOut | None
    modified_at: datetime


class RecipeOut(RecipeSummaryOut):
    ingredients: list[IngredientOut]
    steps: list[StepOut]
    photos: list[MediaOut]
    attachments: list[MediaOut]
    synced_at: datetime


class RecipePageOut(BaseModel):
    items: list[RecipeSummaryOut]
    total: int
    limit: int
    offset: int


class HealthOut(BaseModel):
    status: Literal["ok"]
    last_successful_sync: dict[str, datetime | None]


def create_app(engine: Engine, media: MediaStore, cors_allow_origins: list[str] | None = None) -> FastAPI:
    repo = RecipeRepository(engine)
    app = FastAPI(title="Partner Recipes API", version="1.0.0")
    app.add_middleware(CORSMiddleware, allow_origins=cors_allow_origins or ["*"], allow_methods=["GET"])

    def media_out(media_file: MediaFile | None) -> MediaOut | None:
        if media_file is None or media_file.storage_key is None:
            return None
        return MediaOut(filename=media_file.filename, content_type=media_file.content_type,
                        url=media.url(media_file.storage_key))

    def summary_fields(recipe: Recipe) -> dict:
        first_image = next((m for m in recipe.media_files() if (m.content_type or "").startswith("image/")), None)
        return dict(
            id=recipe.public_id,
            partner=recipe.partner,
            kind=recipe.kind,
            title=recipe.title,
            summary=recipe.summary,
            thumbnail=media_out(first_image),
            modified_at=recipe.modified_at,
        )

    def recipe_out(stored: StoredRecipe) -> RecipeOut:
        recipe = stored.recipe
        return RecipeOut(
            **summary_fields(recipe),
            ingredients=[IngredientOut(item=i.item, quantity=i.quantity) for i in recipe.ingredients],
            steps=[StepOut(text=s.text, image=media_out(s.image)) for s in recipe.steps],
            photos=[media_out(m) for m in recipe.photos if m.storage_key],
            attachments=[media_out(m) for m in recipe.attachments if m.storage_key],
            synced_at=stored.synced_at,
        )

    @app.get("/recipes", response_model=RecipePageOut)
    def list_recipes(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
        rows, total = repo.list_page(limit=limit, offset=offset)
        items = [RecipeSummaryOut(**summary_fields(r.recipe)) for r in rows]
        return RecipePageOut(items=items, total=total, limit=limit, offset=offset)

    @app.get("/recipes/{recipe_id}", response_model=RecipeOut)
    def get_recipe(recipe_id: str):
        try:
            partner, external_id = parse_public_id(recipe_id)
        except ValueError:
            raise HTTPException(404, "recipe not found")
        stored = repo.get(partner, external_id)
        if stored is None:
            raise HTTPException(404, "recipe not found")
        return recipe_out(stored)

    @app.get("/health", response_model=HealthOut)
    def health():
        last = repo.last_successful_sync()
        return HealthOut(status="ok", last_successful_sync={name: last.get(name) for name in PARTNERS})

    if isinstance(media, LocalMediaStore):
        @app.get("/media/{key:path}", include_in_schema=False)
        def get_media(key: str):
            try:
                path = media.path(key)
            except ValueError:
                raise HTTPException(404)
            if not path.is_file():
                raise HTTPException(404)
            return FileResponse(path)

    return app


def create_app_from_env() -> FastAPI:
    settings = get_settings()
    return create_app(
        make_engine(settings.database_url, settings.database_iam_auth),
        make_media_store(settings),
        settings.cors_allow_origins,
    )


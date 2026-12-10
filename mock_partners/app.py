import json
from collections import Counter
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response

FIXTURES = Path(__file__).parent / "fixtures"
SCENARIOS = sorted(p.name for p in FIXTURES.iterdir() if p.is_dir())
MEDIA = Path(__file__).parent / "media"


def create_mock_app(scenario: str = "day1") -> FastAPI:
    app = FastAPI(title="Mock partner APIs")
    app.state.scenario = scenario
    app.state.requests = Counter()

    def load(request: Request, partner: str, relative: str) -> dict:
        app.state.requests[partner] += 1
        path = FIXTURES / app.state.scenario / partner / relative
        if not path.is_file():
            raise HTTPException(404, "not found")
        base_url = str(request.base_url).rstrip("/")
        return json.loads(path.read_text().replace("{{BASE_URL}}", base_url))

    def fake_file(partner: str, name: str) -> Response:
        app.state.requests[partner] += 1
        if name.endswith(".pdf"):
            return Response((MEDIA / "sample.pdf").read_bytes(), media_type="application/pdf")
        return Response((MEDIA / "sample.jpg").read_bytes(), media_type="image/jpeg")

    @app.get("/partner-a/recipes")
    def a_list(request: Request, page: int = 1):
        return load(request, "partner_a", f"list_page_{page}.json")

    @app.get("/partner-a/recipes/{recipe_id}")
    def a_detail(request: Request, recipe_id: str):
        return load(request, "partner_a", f"recipes/{Path(recipe_id).name}.json")

    @app.get("/partner-a/files/{name}")
    def a_file(name: str):
        return fake_file("partner_a", name)

    @app.get("/partner-b/v2/recipes")
    def b_list(request: Request, cursor: str = ""):
        return load(request, "partner_b", f"list_cursor_{Path(cursor).name or 'START'}.json")

    @app.get("/partner-b/v2/recipes/{recipe_id}")
    def b_detail(request: Request, recipe_id: str):
        return load(request, "partner_b", f"recipes/{Path(recipe_id).name}.json")

    @app.get("/partner-b-cdn/{path:path}")
    def b_file(path: str):
        return fake_file("partner_b", Path(path).name)

    @app.post("/_mock/scenario/{name}")
    def set_scenario(name: str):
        if name not in SCENARIOS:
            raise HTTPException(404, f"unknown scenario; choose from {SCENARIOS}")
        app.state.scenario = name
        return {"scenario": name}

    @app.get("/_mock/requests")
    def request_counts():
        return {"scenario": app.state.scenario, "requests": dict(app.state.requests)}

    return app


app = create_mock_app()

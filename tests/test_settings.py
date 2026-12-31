import asyncio
import json
from contextlib import asynccontextmanager

import httpx

from ocean.api import app_factory
from ocean.config import Settings

ADMIN = "test-settings-admin"
KEY = "only-for-this-mock"


def setup(monkeypatch):
    monkeypatch.setenv("OCEAN_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("OCEAN_VIEWER_TOKEN", "test-readonly-token")


@asynccontextmanager
async def session(path, handler=None):
    app = app_factory(Settings.read(), path, httpx.MockTransport(handler) if handler else None)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost",
            headers={"Authorization": "Bearer " + ADMIN},
        ) as client,
    ):
        yield client, app.state.runtime


def payload(data, section, **changes):
    return dict(
        section=section, revision=data["revision"], values=dict(data["values"][section], **changes)
    )


def online(data):
    return payload(
        data,
        "model",
        provider="openai",
        name="test-model",
        base_url="https://model.example/v1",
        input_per_million=1,
        output_per_million=2,
    )


async def test_secret_switch_and_restart(tmp_path, monkeypatch):
    setup(monkeypatch)
    async with session(tmp_path) as (c, rt):
        for url in ("/api/settings", "/api/settings/test"):
            for method in ("GET", "POST"):
                assert (
                    await c.request(
                        method, url, headers={"Authorization": "Bearer test-readonly-token"}
                    )
                ).status_code == 403
        initial = rt.status()
        data = (await c.get("/api/settings")).json()
        change = online(data)
        assert (await c.post("/api/settings", json=change)).status_code == 422
        change["api_key"] = KEY
        saved = await c.post("/api/settings", json=change)
        assert saved.status_code == 200 and KEY not in saved.text
        assert saved.json()["configured"]["model"]
        assert (tmp_path / "services.local.json").stat().st_mode & 0o777 == 0o600
        assert rt.status()["model"] == "test-model"
        assert rt.status()["head"] == initial["head"]
        assert (await c.post("/api/settings", json=change)).status_code == 409
        old = payload(saved.json(), "model", name="next")
        assert (await c.post("/api/settings", json=old)).is_success
        assert KEY not in (await c.get("/api/history")).text
    async with session(tmp_path) as (c, rt):
        assert rt.services.headers("MODEL")["Authorization"] == "Bearer " + KEY
        assert rt.status()["model"] == "next"
        assert rt.status()["individual"] == initial["individual"]
        data = (await c.get("/api/settings")).json()
        different = payload(data, "model", base_url="https://different.example/v1")
        for url in ("/api/settings", "/api/settings/test"):
            assert (await c.post(url, json=different)).status_code == 422
        cleared = dict(payload(data, "model", provider="demo"), clear_key=True)
        assert (await c.post("/api/settings", json=cleared)).is_success
        assert not rt.cfg.key("model")
        assert KEY not in (tmp_path / "services.local.json").read_text()


async def test_isolated_tests_and_service_budget(tmp_path, monkeypatch):
    setup(monkeypatch)
    requests = []

    def handle(req):
        assert req.headers["authorization"] == "Bearer " + KEY
        requests.append(req)
        if req.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]})
        if req.url.path.endswith("/search"):
            return httpx.Response(200, json={"results": []})
        assert len(json.loads(req.content)["messages"]) == 1
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n',
        )

    async with session(tmp_path, handle) as (c, rt):
        data = (await c.get("/api/settings")).json()
        edits = [
            online(data),
            payload(data, "embedding", name="e", provider="openai", input_per_million=1),
            payload(data, "search", provider="tavily", per_request=0.01),
        ]
        for change in edits:
            response = await c.post("/api/settings/test", json=dict(change, api_key=KEY))
            assert response.status_code == 200 and KEY not in response.text
        assert len(requests) == 3
        assert rt.status()["today"]["calls"] == 3 and rt.status()["count"] == 0
        assert not (tmp_path / "services.local.json").exists()
        assert (await c.get("/api/settings")).json() == data
        assert not rt.db.events(0)
        budget = payload(data, "limits", daily_requests=3)
        updated = (await c.post("/api/settings", json=budget)).json()
        assert (
            await c.post("/api/settings/test", json=dict(online(updated), api_key=KEY))
        ).status_code == 429
        assert len(requests) == 3


async def test_active_invalid_and_safe_changes(tmp_path, monkeypatch):
    setup(monkeypatch)
    monkeypatch.setenv("OCEAN_MODEL_KEY", KEY)
    async with session(tmp_path) as (c, rt):
        data = (await c.get("/api/settings")).json()
        budget = payload(data, "limits", daily_usd=3)
        await rt.control("start")
        await asyncio.sleep(0)
        assert (await c.post("/api/settings", json=budget)).status_code == 409
        await rt.control("stop")
        for invalid in [
            payload(data, "limits", daily_usd=-1),
            payload(data, "model", context=1000),
            payload(data, "model", base_url="https://me:pass@example.com"),
            online(data),
        ]:
            assert (await c.post("/api/settings", json=invalid)).status_code == 422
        assert (await c.post("/api/settings", json=budget)).is_success
        assert rt.services.cfg.limits.daily_usd == 3
        assert KEY not in (tmp_path / "services.local.json").read_text()

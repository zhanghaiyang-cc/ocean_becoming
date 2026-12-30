import httpx

from ocean.api import app_factory
from ocean.config import Settings


async def test_access_and_preview(tmp_path, monkeypatch):
    for role in ("ADMIN", "CREATOR", "VIEWER"):
        monkeypatch.setenv("OCEAN_" + role + "_TOKEN", role * 5)
    app = app_factory(Settings.read(), tmp_path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c,
    ):
        assert (await c.get("/api/runtime")).status_code == 401
        c.headers["Authorization"] = "Bearer " + "VIEWER" * 5
        assert (await c.post("/api/runtime/start")).status_code == 403
        c.headers["Authorization"] = "Bearer " + "CREATOR" * 5
        assert (await c.get("/api/runtime")).status_code == 403
        msg = {"sender_id": "human_001", "sender_name": "spoof", "content": "hello"}
        c.headers["Idempotency-Key"] = "m1"
        assert (await c.post("/api/messages", json=dict(msg, sender_id="other"))).status_code == 403
        assert (await c.post("/api/messages", json=msg)).status_code == 201
        assert (await c.post("/api/messages", json=msg)).status_code == 200
        assert (await c.post("/api/messages", json=dict(msg, content="diff"))).status_code == 409
        assert len((await c.get("/api/messages")).json()) == 1
        assert app.state.runtime.db.one("select name from inbox")["name"] == "Creator"
        c.headers["Authorization"] = "Bearer " + "ADMIN" * 5
        req = dict(expected_head=1, mode="full", checkpoint_id=1, reason="verify")
        c.headers["X-Preview"] = "wrong"
        assert (await c.post("/api/restores", json=req)).status_code == 409
        c.headers["X-Preview"] = (await c.post("/api/restores/preview", json=req)).json()["preview"]
        r = await c.post("/api/restores", json=req)
        assert r.status_code == 200 and r.json()["version"] == 2
        assert (await c.post("/api/restores", json=req)).json() == r.json()
        assert len((await c.get("/api/identity/versions")).json()) == 2
        assert (await c.get("/api/identity/diff?a=1&b=2")).json()["diff"] == ""
        assert (await c.get("/api/checkpoints")).json()[0]["id"] == 2

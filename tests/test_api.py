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


async def test_proactive_messages_in_empty_cycles(tmp_path, monkeypatch):
    import json

    from ocean.services import Retry

    monkeypatch.setenv("OCEAN_CREATOR_TOKEN", "CREATOR" * 5)
    monkeypatch.setenv("OCEAN_ADMIN_TOKEN", "ADMIN" * 5)
    monkeypatch.setattr("ocean.runtime.backoff", lambda _: 0)
    app = app_factory(Settings.read(), tmp_path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c,
    ):
        rt = app.state.runtime
        contexts = []

        async def model(messages, tools, t):
            context = json.loads(messages[1]["content"])
            if t.called:
                if t.id == 1 and t.attempt == 1:
                    raise Retry("failed after staging")
                return "", []
            contexts.append(context)
            assert "主动" in messages[0]["content"]
            assert "send_message" in [tool["function"]["name"] for tool in tools]
            recipient = context["authorized_recipients"][0]
            assert recipient == {"id": "human_001", "name": "Creator", "type": "human"}
            args = {"recipient_id": recipient["id"], "content": "海边的风是什么声音？"}
            if t.id == 1:
                assert context["inbox"] == [] and context["recent_outgoing"] == []
            elif t.id == 3:
                args.update(reply_to=context["inbox"][0]["id"], content="收到了")
            else:
                return "保持沉默", []
            return "", [
                {
                    "id": "send",
                    "type": "function",
                    "function": {"name": "send_message", "arguments": json.dumps(args)},
                }
            ]

        rt.services.generate = model
        c.headers["Authorization"] = "Bearer " + "CREATOR" * 5
        await rt.cycle()
        await rt.cycle()
        assert contexts[-1]["recent_outgoing"][0]["excerpt"] == "海边的风是什么声音？"
        rows = (await c.get("/api/messages")).json()
        assert len(rows) == 1
        assert rows[0]["kind"] == "proactive" and rows[0]["reply_to"] is None
        assert rows[0]["direction"] == "out" and rows[0]["sender"] == "human_001"
        assert rt.status()["last_sent_cycle"] == 1
        sent = [e for e in rt.db.events(0) if e["kind"] == "message.sent"]
        assert len(sent) == 1 and sent[0]["payload"]["id"] == rows[0]["id"]
        assert sent[0]["attempt"] == 2
        c.headers["Idempotency-Key"] = "test"
        response = await c.post("/api/messages", json={"sender_id": "human_001", "content": "你好"})
        await rt.cycle()
        rows = (await c.get("/api/messages")).json()
        reply = next(row for row in rows if row["kind"] == "reply")
        assert reply["reply_to"] == response.json()["message_id"]
        assert next(row for row in rows if row["kind"] == "incoming")["replied"]
        rt.db.restore(
            dict(mode="full", checkpoint_id=1, expected_head=rt.db.head()["id"], reason="test"), "r"
        )
        await rt.cycle()
        assert not contexts[-1]["recent_outgoing"]
        assert len((await c.get("/api/messages")).json()) == 3

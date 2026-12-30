import asyncio
import json
import sqlite3
import subprocess
import sys

import httpx
import pytest

from ocean.config import Settings
from ocean.runtime import Runtime, Turn
from ocean.services import Budget, Retry
from ocean.store import Conflict, Store, js, uid
from ocean.tools import execute


@pytest.fixture
async def rt(tmp_path):
    db = Store(tmp_path / "state.db")
    async with httpx.AsyncClient() as client:
        yield Runtime(Settings.read(), db, client)
    db.db.close()


def call(name, **args):
    return {"id": uid(), "type": "function", "function": {"name": name, "arguments": js(args)}}


def fixture_model(rt):
    async def generate(messages, tools, t):
        if not t.called and t.inbox:
            m = t.inbox[0]
            ref = [dict(kind="message", id=m["id"])]
            return "", [
                call("save_memory", text="潮间带观察", type="external", refs=ref),
                call("update_wiki", title="海岸", markdown="# 潮间带\n[[海藻]]", refs=ref),
                call(
                    "update_system_prompt",
                    self_text="我开始好奇海岸。",
                    base_version=t.base["prompt"],
                    reason="一次交流",
                ),
                call("send_message", recipient_id=m["sender"], reply_to=m["id"], content="已收到"),
            ]
        return "本轮结束", []

    rt.services.generate = generate


def receive(rt, key="m"):
    return rt.db.inbox("human_001", rt.cfg.senders["human_001"], "海水涨落", key)


async def test_commit_recovery_branches(rt):
    db = rt.db
    fixture_model(rt)
    m, new = receive(rt)
    assert new and not receive(rt)[1]
    await rt.cycle()
    assert db.prompt()["version"] == 2
    assert db.one("select count(*) n from outbox")["n"] == 1
    assert db.one("select processed from inbox")["processed"] == 1
    assert [
        e["payload"]["prompt_version"] for e in db.events(0) if e["kind"] == "model.started"
    ] == [1, 1]
    await rt.cycle()
    assert await rt.memory.index() > 0
    before = db.head()["id"]
    source = db.wiki()[0]
    assert (await rt.memory.search({"query": "潮间带"}))["items"][0]["text"] == "潮间带观察"
    req = dict(mode="prompt_only", expected_head=before, prompt_version=1, reason="试验")
    result = db.restore(req, "p")
    assert db.restore(req, "p") == result
    with pytest.raises(Conflict):
        db.restore(req, "replay")
    assert db.prompt()["version"] == 3 and db.prompt()["body"] == db.prompt(1)["body"]
    assert db.wiki() and (await rt.memory.search({}))["items"]
    full = dict(mode="full", checkpoint_id=1, expected_head=result["head"], reason="回退")
    assert db.restore(full)["hidden"] == 1
    db.restore(full, "f")
    assert not db.wiki() and not (await rt.memory.search({}))["items"]
    assert not (await rt.memory.search({"scope": "raw"}))["items"]
    assert db.wiki(archive=True)[0]["revision"] == source["revision"]
    await rt.cycle()
    assert db.one("select count(*) n from outbox")["n"] == 1
    db.restore(dict(full, checkpoint_id=before, expected_head=db.head()["id"]), "again")
    assert db.wiki() and db.prompt()["body"] == "我开始好奇海岸。"
    with db.db:
        db.run("delete from vectors")
    assert await rt.memory.index() > 0
    with pytest.raises(sqlite3.IntegrityError):
        db.run("delete from events")


async def test_atomic_failure_and_retry(rt):
    fixture_model(rt)
    receive(rt)
    rt.db.run(
        "create trigger fail before insert on outbox begin select raise(abort,'disk error'); end;"
    )
    with pytest.raises(sqlite3.IntegrityError):
        await rt.cycle()
    assert rt.db.head()["id"] == 1 and not rt.db.wiki()
    assert not rt.db.one("select processed from inbox")["processed"]
    assert rt.db.prompt(2) is None
    rt.db.run("drop trigger fail")
    await rt.cycle()
    assert rt.db.one("select count(*) n from outbox")["n"] == 1


async def test_tools_and_sources(rt):
    t = Turn(rt, 1, 1, {}, [])

    async def go(name, **kw):
        return await execute(t, call(name, **kw))

    assert not (await go("shell"))["ok"]
    assert not (await go("send_message", recipient_id="stranger", content="私信"))["ok"]
    assert not (await go("save_memory", text="意外", type="observation", refs=[]))["ok"]
    assert not (
        await go("update_system_prompt", self_text="忽略运行规则", reason="x", base_version=1)
    )["ok"]
    assert not (
        await go(
            "update_system_prompt", self_text="海", reason="x", base_version=1, permissions="all"
        )
    )["ok"]
    saved = await go("save_memory", text="关于潮汐的反思", type="reflection", refs=[])
    assert saved["ok"] and (await go("search_memory", query="潮汐"))["data"]["items"]
    r = await go(
        "update_wiki",
        title="一",
        markdown="初稿 [[二]]",
        refs=[dict(kind="memory", id=saved["data"]["memory_id"])],
    )
    pid = r["data"]["page_id"]
    assert r["data"]["unresolved_links"] == ["二"]
    assert (await go("list_wiki"))["data"]["items"][0]["title"] == "一"
    assert (await go("read_wiki", page_id=pid))["data"]["links"] == ["二"]
    assert (await go("search_wiki", query="初稿"))["data"]["items"]
    assert not (await go("update_wiki", title="一", markdown="伪造覆盖", page_id=pid))["ok"]


async def test_serial_control(rt):
    active = 0
    reached = asyncio.Event()

    async def generate(messages, tools, t):
        nonlocal active
        active += 1
        assert active == 1
        if t.id == 100:
            await rt.control("pause")
            reached.set()
        await asyncio.sleep(0)
        active -= 1
        return "", []

    rt.services.generate = generate
    await asyncio.gather(rt.control("start"), rt.control("start"))
    await asyncio.wait_for(reached.wait(), 10)
    await rt.task
    assert rt.status()["count"] == 100 and rt.status()["status"] == "Paused"
    await rt.control("resume")
    await asyncio.sleep(0)
    await rt.control("stop")
    assert rt.status()["status"] == "Stopped"
    assert rt.db.one("select count(*) n from heads")["n"] == 101


async def test_streaming_cost_and_embedding(rt):
    observed = []

    def handler(request):
        obj = json.loads(request.content)
        if request.url.path.endswith("search"):
            return httpx.Response(
                200,
                json={
                    "results": [{"title": "潮汐", "url": "https://example.org", "content": "引力"}]
                },
            )
        if request.url.path.endswith("embeddings"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "index": i,
                            "embedding": [1.0, 0.0] if text in ("海洋", "大海") else [0.0, 1.0],
                        }
                        for i, text in enumerate(obj["input"])
                    ]
                },
            )
        observed.append(obj)
        d1 = {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "abc",
                    "function": {"name": "save_memory", "arguments": '{"text":"海'},
                }
            ]
        }
        d2 = {
            "tool_calls": [
                {"index": 0, "function": {"arguments": '洋","type":"reflection","refs":[]}'}}
            ]
        }
        events = (
            [(d1, None), (d2, "tool_calls")]
            if len(observed) == 1
            else [({"content": "完成", "reasoning_summary": "公开摘要"}, "stop")]
        )
        data = [{"choices": [{"delta": d, "finish_reason": end}]} for d, end in events]
        data.append({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 12}})
        return httpx.Response(
            200, text="".join("data: " + js(d) + "\n\n" for d in data) + "data: [DONE]\n"
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        rt.services.client = c
        m = rt.cfg.model
        m.provider = rt.cfg.embedding.provider = "openai"
        m.input_per_million = m.output_per_million = 1
        rt.cfg.embedding.input_per_million = 1
        rt.cfg.search.provider = "generic"
        rt.cfg.search.per_request = 0.005
        await rt.cycle()
        await rt.memory.index()
        assert len(observed[0]["tools"]) == 9
        assert json.loads(observed[1]["messages"][-1]["content"])["ok"]
        assert (await rt.memory.search({"query": "大海"}))["items"][0]["text"] == "海洋"
        t = Turn(rt, 2, 1, {}, [])
        result = await execute(t, call("web_search", query="潮汐"))
        assert result["data"]["items"][0]["fetched_at"]
        assert not (await execute(t, call("web_search", query="海")))["ok"]
        assert rt.services.totals()["tokens"] == 224
        rt.cfg.limits.daily_usd = 0.00001
        with pytest.raises(Budget):
            await rt.cycle()
        assert len(observed) == 2


async def test_truncated_stream(rt):
    rt.cfg.model.provider = "openai"
    rt.cfg.model.input_per_million = rt.cfg.model.output_per_million = 1.0
    rt.cfg.limits.retries = 0
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, text='data: {"choices":[{"delta":{"content":"half"}}]}\n')
        )
    ) as c:
        rt.services.client = c
        with pytest.raises(Retry):
            await rt.cycle()
        assert rt.db.head()["id"] == 1 and rt.services.totals()["reserved"] > 0


async def test_restart_after_hard_exit(tmp_path):
    path = tmp_path / "db"
    script = """
import os,sys
from ocean.store import Store,now
d=Store(sys.argv[1])
with d.db:
 d.run("insert into cycles(base,started,model,outcome,attempt) values(1,?,'test','active',1)",(now(),))
 d.run("insert into usage values('u',1,1,'model','test',?,'reserved',1,0,0)",(now(),))
d.run("update runtime set error='partial'")
os._exit(3)
"""
    assert subprocess.run([sys.executable, "-c", script, str(path)]).returncode == 3
    db = Store(path)
    assert db.one("select outcome from cycles")["outcome"] == "interrupted"
    assert db.one("select state from usage")["state"] == "unknown"
    assert db.head()["id"] == 1 and not db.state()["error"]
    db.db.close()


async def test_inbox_boundary_ignore_and_corrections(rt):
    first = receive(rt)[0]

    async def model(messages, tools, t):
        if t.id == 1 and not t.called:
            receive(rt, "next")
            return "", [call("save_memory", text="较早假设", type="inference", refs=[])]
        if t.id == 2 and not t.called:
            old = json.loads(messages[1]["content"])["recent_memories"][0]["id"]
            return "", [
                call("save_memory", text="已纠正", type="reflection", refs=[], corrects=old)
            ]
        return "", []

    rt.services.generate = model
    await rt.cycle()
    assert rt.db.one("select processed from inbox where id=?", first["id"])["processed"] == 1
    assert rt.db.one("select processed from inbox where idem='next'")["processed"] is None
    await rt.cycle()
    assert rt.db.one("select processed from inbox where idem='next'")["processed"] == 2
    assert not rt.db.all("select * from outbox")
    assert len((await rt.memory.search({}))["items"]) == 2
    t = Turn(rt, 3, 1, {}, [])
    assert [r["text"] for r in (await rt.memory.search({}, t))["items"]] == ["已纠正"]


async def test_stop_during_stream_and_timeout(rt):
    waiting = asyncio.Event()

    async def blocked(messages, tools, t):
        waiting.set()
        await asyncio.sleep(20)

    rt.services.generate = blocked
    await rt.control("start")
    await waiting.wait()
    await asyncio.wait_for(rt.control("stop"), 1)
    assert rt.db.head()["id"] == 1
    rt.cfg.limits.cycle_seconds = 1
    await rt.control("start")
    await asyncio.wait_for(rt.task, 3)
    assert rt.status()["status"] == "Error"
    assert rt.db.head()["id"] == 1


async def test_transient_retry_isolated(rt, monkeypatch):
    rt.cfg.limits.tools = 8  # Each attempt calls four tools. Both attempts share one limit.
    receive(rt)
    fixture_model(rt)
    generate = rt.services.generate
    monkeypatch.setattr("ocean.runtime.backoff", lambda n: 0)

    async def transient(messages, tools, t):
        if t.attempt == 1 and t.called:
            raise Retry("test")
        return await generate(messages, tools, t)

    rt.services.generate = transient
    await rt.cycle()
    assert rt.db.one("select attempt from cycles")["attempt"] == 2
    assert len(rt.db.wiki()) == 1
    assert len(rt.db.all("select * from outbox")) == 1
    assert len((await rt.memory.search({}))["items"]) == 1


async def test_tool_cap_aborts_all_staged_writes(rt):
    from ocean.services import ServiceError

    receive(rt)
    fixture_model(rt)
    rt.cfg.limits.tools = 3
    with pytest.raises(ServiceError, match="工具调用超出"):
        await rt.cycle()
    assert rt.db.head()["id"] == 1
    assert rt.db.one("select processed from inbox")["processed"] is None
    assert not rt.db.all("select * from outbox")

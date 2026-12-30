import asyncio
import time

import httpx

from ocean.config import Settings
from ocean.runtime import Runtime
from ocean.store import Store


async def test_1000_rounds(tmp_path):
    path = tmp_path / "state.db"
    db = Store(path)
    async with httpx.AsyncClient() as client:
        rt = Runtime(Settings.read(), db, client)

        async def scripted(messages, tools, t):
            if t.id == 1000:
                await rt.control("pause")
            return "离线回归测试", []

        rt.services.generate = scripted
        started = time.monotonic()
        await rt.control("start")
        await asyncio.wait_for(rt.task, 120)
        assert rt.status()["status"] == "Paused"
        assert rt.status()["count"] == 1000
        assert db.head()["id"] == 1001
        assert db.one("select count(*) n from memories")["n"] == 1000
        assert db.one("select count(*) n from vectors")["n"] == 999
        print(f"1000 cycles in {time.monotonic() - started:.2f}s, DB and WAL {db.size()} bytes")
        original = db.state()
        db.db.close()
        db = Store(path)
        cfg = Settings.read()
        cfg.model.name = "another-model"
        rt = Runtime(cfg, db, client)
        assert rt.status()["individual"] == original["individual"]
        assert rt.status()["head"] == original["head"]
        assert rt.status()["model"] == "another-model"
        assert db.one("pragma integrity_check")["integrity_check"] == "ok"
        db.db.close()

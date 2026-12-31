import asyncio
import sqlite3
import time
from datetime import datetime

import httpx

from .memory import Memory
from .prompts import RUNTIME
from .services import Budget, Retry, ServiceError, Services, backoff
from .store import Conflict, js, now, uid
from .tools import definitions, execute


class Turn:
    def __init__(self, rt, cid, attempt, clock, inbox):
        self.rt = rt
        self.cfg, self.db, self.services, self.memory = rt.cfg, rt.db, rt.services, rt.memory
        self.id, self.attempt, self.clock, self.inbox = cid, attempt, clock, inbox
        self.base = self.db.head()
        self.memories, self.pages, self.out = [], {}, []
        self.called, self.sources = set(), set()
        self.change = None
        self.external_text = []

    def emit(self, kind, data):
        with self.db.db:
            return self.db.event(kind, data, self.id, self.attempt)

    def raw(self, text, kind, source, eid):
        for i in range(0, len(text), 1500):
            self.memories.append(
                dict(
                    id=uid(),
                    scope="raw",
                    text=text[i : i + 1500],
                    source=source,
                    type=kind,
                    refs=[{"kind": "event", "id": str(eid)}],
                )
            )

    async def run(self):
        self.rt.phase = "context"
        model = self.cfg.model
        schema = definitions()
        context = {
            "clock": self.clock,
            "version": self.base["prompt"],
            "self": self.db.prompt()["body"],
            "inbox": [],
            "authorized_recipients": [
                {"id": key, "name": who.name, "type": who.type}
                for key, who in self.cfg.senders.items()
            ],
            "recent_outgoing": [],
            "previous": self.base["summary"],
            "wiki": [],
            "recent_memories": [],
        }
        # UTF-8 byte count is a conservative estimate for common byte-level tokenizers.
        capacity = (
            model.context - model.output - len(js(schema).encode()) - len(RUNTIME.encode()) - 512
        )

        def fits():
            return len(js(context).encode()) <= capacity

        if self.inbox and len(js(self.inbox[0]).encode()) + len(js(context).encode()) > capacity:
            context["previous"] = ""
        if not fits():
            context["previous"] = ""
        if not fits():
            raise ServiceError("上下文过小，无法容纳固定内容")
        for m in self.inbox:
            context["inbox"].append(m)
            if not fits():
                context["inbox"].pop()
                if not context["inbox"]:
                    raise ServiceError("首条消息超出上下文预算")
                break
        self.inbox = context["inbox"]
        for m in self.inbox:
            eid = self.emit("message.read", m)
            self.raw(m["content"], "external", m["sender"], eid)
        # Stay on the active checkpoint branch. Incoming messages always take priority.
        for sent in self.db.all(
            """select o.recipient as recipient_id, o.created, o.reply_to,
                      substr(o.content,1,180) as excerpt
               from outbox o join heads h on h.cycle=o.cycle join visible v on v.id=h.id
               order by o.rowid desc limit 3"""
        ):
            if sent["recipient_id"] not in self.cfg.senders:
                continue
            context["recent_outgoing"].append(sent)
            if not fits():
                context["recent_outgoing"].pop()
                break
        for w in self.db.wiki()[:20]:
            context["wiki"].append({k: w[k] for k in ("page_id", "title", "revision")})
            if not fits():
                context["wiki"].pop()
                break
        recent = await self.memory.search({"limit": 3}, self)
        for m in recent["items"]:
            context["recent_memories"].append(
                {k: m[k] for k in ("id", "text", "source", "type", "created")}
            )
            if not fits():
                context["recent_memories"].pop()
                break
        self.emit(
            "memory.recalled",
            {
                "ids": [m["id"] for m in context["recent_memories"]],
                "recall_id": recent["recall_id"],
            },
        )
        messages = [
            {"role": "system", "content": RUNTIME},
            {"role": "user", "content": js(context)},
        ]
        summary = []
        while True:
            self.rt.phase = "model"
            self.rt.models += 1
            if self.rt.models > self.cfg.limits.model_calls:
                raise ServiceError("模型调用达到单轮上限")
            enabled = schema if self.rt.tools < self.cfg.limits.tools else []
            if (
                len(js(messages).encode()) + len(js(enabled).encode()) + model.output + 128
                > model.context
            ):
                if len(messages) > 2:
                    self.emit("context.limit", {"reason": "已保留完整工具结果，结束本轮"})
                    break
                raise ServiceError("上下文预算不足")
            self.emit(
                "model.started",
                {
                    "model": model.name,
                    "prompt_version": self.base["prompt"],
                    "base": self.base["id"],
                    "provider": model.provider,
                },
            )
            text, calls = await self.services.generate(messages, enabled, self)
            if text:
                eid = self.emit("model.output", text)
                self.raw(text, "reflection", "model", eid)
                summary.append(text)
            if not calls:
                break
            if len(calls) + self.rt.tools > self.cfg.limits.tools:
                raise ServiceError("工具调用超出单轮上限")
            messages.append({"role": "assistant", "content": text or None, "tool_calls": calls})
            self.rt.phase = "tools"
            for call in calls:
                self.rt.tools += 1
                result = await execute(self, call)
                self.raw(
                    js({"call": call, "result": result})[:8000],
                    "observation",
                    "tool",
                    self.last_result,
                )
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": js(result)})
            if self.rt.models >= self.cfg.limits.model_calls:
                break
        return "\n".join(summary)


class Runtime:
    def __init__(self, cfg, db, client):
        self.cfg, self.db = cfg, db
        self.services = Services(cfg, db, client)
        self.memory = Memory(self.services)
        self.task = None
        self.phase = "idle"
        self.tick = None
        self.current = None
        self.stopping = False
        self.searched = False

    def configure(self, cfg):
        self.cfg = cfg
        self.services = Services(cfg, self.db, self.services.client)
        self.memory = Memory(self.services)

    def uptime(self):
        return self.db.state()["uptime"] + (
            time.monotonic() - self.tick if self.tick is not None else 0
        )

    def status(self):
        s = self.db.state()
        active = self.task and not self.task.done()
        return dict(
            s,
            status="Running" if active else s["desired"],
            phase=self.phase,
            uptime=self.uptime(),
            cycle=self.current or self.db.one("select max(id) id from cycles")["id"],
            count=self.db.one("select count(*) n from cycles")["n"],
            model=self.cfg.model.name,
            provider=self.cfg.model.provider,
            embedding=self.cfg.embedding.provider,
            search=self.cfg.search.provider,
            version=self.db.head()["prompt"],
            last_sent_cycle=self.db.one(
                "select coalesce((select cycle from outbox order by rowid desc limit 1),0) as n"
            )["n"],
            memories=self.db.one(
                "select count(*) n from memories m join visible v on m.head=v.id where scope='selected'"
            )["n"],
            wiki=self.db.one(
                "select count(distinct page_id) n from wiki w join visible v on w.head=v.id"
            )["n"],
            usage=self.services.totals(),
            today=self.services.totals(now()[:10]),
            limits=self.cfg.limits.model_dump(),
        )

    def state(self, target, error=""):
        with self.db.db:
            self.db.run("update runtime set desired=?,error=?", (target, error))
            self.db.event("runtime." + target.lower(), {"error": error})

    async def control(self, action):
        s = self.db.state()["desired"]
        active = self.task and not self.task.done()
        if action in ("start", "resume"):
            if self.stopping:
                raise Conflict("正在停止")
            if active:
                if s == "Running":
                    return self.status()
                raise Conflict("正在结束当前轮次")
            if action == "resume" and s != "Paused":
                raise Conflict("仅可恢复已暂停的运行")
            self.cfg.validate_services()
            self.state("Running")
            self.task = asyncio.create_task(self.loop())
        elif action == "pause":
            if s == "Running":
                self.state("Paused")
        elif action == "stop":
            self.state("Stopped")
            await self.cancel()
        else:
            raise ValueError("无效操作")
        return self.status()

    async def cancel(self):
        self.stopping = True
        try:
            if self.task and not self.task.done():
                self.task.cancel()
                try:
                    await self.task
                except asyncio.CancelledError:
                    pass
        finally:
            self.stopping = False

    async def loop(self):
        self.tick = time.monotonic()
        try:
            while self.db.state()["desired"] == "Running":
                if self.db.size() > self.cfg.limits.max_db_mb * 1024**2:
                    raise Budget("本地数据达到容量上限")
                if self.cfg.model.provider != "demo":
                    self.phase = "rate_limit"
                    await self.services.slot(lambda: self.db.state()["desired"] != "Running")
                    if self.db.state()["desired"] != "Running":
                        break
                await self.cycle()
                await asyncio.sleep(0)  # yield only, no scheduled interval
        except Budget as e:
            self.state("Paused", str(e))
        except Exception as e:
            msg = (
                str(e)
                if isinstance(e, (ServiceError, Retry, Conflict, sqlite3.Error))
                else type(e).__name__
            )
            self.state("Error", msg or "单轮超时")
        finally:
            self.phase = "idle"
            self.tick = None

    async def cycle(self):
        start = time.monotonic()
        ts = now()
        s = self.db.state()
        self.models = self.tools = 0
        self.searched = False
        with self.db.db:
            self.current = self.db.run(
                "insert into cycles(base,started,model,outcome,attempt) values(?,?,?,'active',1)",
                (s["head"], ts, self.cfg.model.name),
            ).lastrowid
            clock = {
                "time": ts,
                "timezone": str(datetime.now().astimezone().tzinfo),
                "first_started": s["started"] or ts,
                "uptime": round(self.uptime(), 3),
                "cycle_id": self.current,
                "since_previous": (
                    datetime.fromisoformat(ts) - datetime.fromisoformat(s["last"])
                ).total_seconds()
                if s["last"]
                else None,
            }
            self.db.run("update runtime set last=?,started=coalesce(started,?)", (ts, ts))
            self.db.event("cycle.started", clock, self.current)
        try:
            inbox = self.db.all(
                "select id,sender,name,type,content,received from inbox where processed is null order by seq limit ?",
                self.cfg.limits.messages,
            )
            async with asyncio.timeout(self.cfg.limits.cycle_seconds):
                self.phase = "index"
                try:
                    await self.memory.index(Turn(self, self.current, 1, clock, inbox))
                except (ValueError, Retry, httpx.HTTPError, ServiceError) as e:
                    with self.db.db:
                        self.db.event("index.pending", {"error": type(e).__name__}, self.current)
                for attempt in range(1, self.cfg.limits.retries + 2):
                    turn = Turn(self, self.current, attempt, clock, inbox)
                    with self.db.db:
                        self.db.run(
                            "update cycles set attempt=? where id=?", (attempt, self.current)
                        )
                    try:
                        summary = await turn.run()
                        self.phase = "commit"
                        self.db.commit(turn, summary, time.monotonic() - start)
                        return
                    except (Retry, httpx.TransportError) as e:
                        if attempt > self.cfg.limits.retries:
                            raise
                        self.phase = "backoff"
                        wait = backoff(attempt - 1)
                        turn.emit("cycle.retry", {"error": type(e).__name__, "seconds": wait})
                        await asyncio.sleep(wait)
        except BaseException as e:
            with self.db.db:
                self.db.run(
                    "update cycles set outcome='aborted',ended=?,duration=? where id=? and outcome='active'",
                    (now(), time.monotonic() - start, self.current),
                )
                self.db.event("cycle.aborted", {"error": type(e).__name__}, self.current)
            raise
        finally:
            if self.tick is not None:
                with self.db.db:
                    self.db.run("update runtime set uptime=?", (self.uptime(),))
                self.tick = time.monotonic()
            self.current = None

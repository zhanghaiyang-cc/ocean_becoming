import asyncio
import difflib
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from filelock import FileLock
from markdown_it import MarkdownIt
from pydantic import Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import ROOT, Settings
from .results import OUTPUT
from .runtime import Runtime
from .services import Budget, Retry, ServiceError
from .settings import Edit, Preferences
from .store import Conflict, Store, decode, js, uid
from .tools import TOOLS, Body, Input, Search, Short, links


class Message(Input):
    sender_id: Short
    sender_name: str = ""
    sender_type: str = ""
    content: Body


class Restore(Input):
    mode: Literal["full", "prompt_only"]
    expected_head: int = Field(gt=0)
    checkpoint_id: int | None = Field(None, gt=0)
    prompt_version: int | None = Field(None, gt=0)
    reason: Short


def require(row):
    if row is None:
        raise HTTPException(404, "记录不存在")
    return row


renderer = (
    MarkdownIt("commonmark", {"html": False, "breaks": True})
    .disable(["image", "link", "autolink"])
    .enable("table")
)


def diff(a, b):
    return "\n".join(
        difflib.unified_diff(
            a.splitlines(), b.splitlines(), fromfile="before", tofile="after", lineterm=""
        )
    )


def app_factory(cfg=None, path=None, transport=None):
    cfg = cfg or Settings.read()
    directory = Path(path or os.getenv("OCEAN_DATA", ROOT / "data"))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    sessions = {}
    keys = {}
    previews = {}
    db = rt = prefs = None

    @asynccontextmanager
    async def lifespan(app):
        nonlocal db, rt, prefs, cfg
        with FileLock(directory / "runtime.lock", timeout=0):
            admin = os.getenv("OCEAN_ADMIN_TOKEN")
            if not admin:
                tokenfile = directory / "admin.token"
                if not tokenfile.exists():
                    with tokenfile.open("x") as f:
                        tokenfile.chmod(0o600)
                        f.write(secrets.token_urlsafe(32))
                admin = tokenfile.read_text().strip()
            if len(admin) < 16:
                raise ValueError("管理员口令至少 16 位")
            keys[admin] = "admin"
            for role, key in [("viewer", os.getenv("OCEAN_VIEWER_TOKEN"))] + [
                ("sender:" + k, os.getenv(v.token_env)) for k, v in cfg.senders.items()
            ]:
                if key:
                    if key in keys or len(key) < 16:
                        raise ValueError("凭据须不同且至少 16 位")
                    keys[key] = role
            prefs = Preferences(directory, cfg)
            cfg = prefs.cfg
            db = Store(directory / "state.db")
            async with httpx.AsyncClient(
                transport=transport, timeout=30, trust_env=False
            ) as client:
                rt = Runtime(cfg, db, client)
                app.state.runtime = rt
                if db.state()["desired"] == "Running":
                    try:
                        await rt.control("start")
                    except ValueError as e:
                        rt.state("Error", str(e))
                try:
                    yield
                finally:
                    await rt.cancel()
                    db.db.close()
                    sessions.clear()
                    keys.clear()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )

    @app.middleware("http")
    async def auth(request: Request, call_next):
        url = request.url.path
        if url.startswith("/api/"):
            header = request.headers.get("authorization", "")
            role = (
                keys.get(header[7:])
                if header.startswith("Bearer ")
                else sessions.get(request.cookies.get("ocean"))
            )
            if not role:
                return JSONResponse({"detail": "请使用本地访问口令登录"}, 401)
            if (
                request.method != "GET"
                and not header.startswith("Bearer ")
                and request.headers.get("x-ocean") != "1"
            ):
                return JSONResponse({"detail": "缺少同源请求标识"}, 403)
            if url.startswith("/api/settings") and role != "admin":
                return JSONResponse({"detail": "需要开发者权限"}, 403)
            if role.startswith("sender:") and url not in ("/api/messages", "/api/identities"):
                return JSONResponse({"detail": "仅允许访问自己的信箱"}, 403)
            if (
                request.method != "GET"
                and role != "admin"
                and not (role.startswith("sender:") and url == "/api/messages")
                and url != "/api/session"
            ):
                return JSONResponse({"detail": "需要开发者权限"}, 403)
            request.state.role = role
        if (
            request.method == "POST"
            and request.headers.get("content-length", "0").isdigit()
            and int(request.headers.get("content-length", "0")) > 65536
        ):
            return JSONResponse({"detail": "请求过大"}, 413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(ValueError)
    @app.exception_handler(RequestValidationError)
    @app.exception_handler(Budget)
    @app.exception_handler(ServiceError)
    @app.exception_handler(Retry)
    @app.exception_handler(httpx.HTTPError)
    async def invalid(_, e):
        code = 409 if isinstance(e, Conflict) else 429 if isinstance(e, Budget) else 422
        return JSONResponse(
            {
                "detail": "参数或服务响应无效"
                if isinstance(e, (RequestValidationError, ValidationError, httpx.HTTPError))
                else str(e)[:200]
            },
            code,
        )

    @app.post("/api/session")
    async def login(request: Request):
        token = secrets.token_urlsafe(32)
        sessions[token] = request.state.role
        r = JSONResponse({"role": request.state.role})
        r.set_cookie("ocean", token, httponly=True, samesite="strict")
        return r

    @app.delete("/api/session")
    async def logout(request: Request):
        sessions.pop(request.cookies.get("ocean"), None)
        r = JSONResponse({})
        r.delete_cookie("ocean")
        return r

    @app.get("/api/settings")
    async def read_settings():
        return prefs.public()

    @app.post("/api/settings/test")
    async def test_settings(edit: Edit):
        return {"message": await prefs.probe(edit, rt)}

    @app.post("/api/settings")
    async def save_settings(edit: Edit):
        nonlocal cfg
        if rt.stopping or (rt.task and not rt.task.done()) or db.state()["desired"] == "Running":
            raise Conflict("请先暂停或停止运行，等待本轮结束再保存")
        cfg = prefs.save(edit)
        rt.configure(cfg)
        with db.db:
            db.event("settings.updated", {"section": edit.section})
        return prefs.public()

    @app.get("/api/tools")
    async def schemas():
        return {
            name: {"input": item[0].model_json_schema(), "output": OUTPUT[name].model_json_schema()}
            for name, item in TOOLS.items()
        }

    @app.get("/api/runtime")
    async def status(request: Request):
        return dict(rt.status(), role=request.state.role)

    @app.post("/api/runtime/{action}")
    async def control(action: str):
        return await rt.control(action)

    @app.get("/api/events")
    async def events(request: Request, after: int = 0):
        start = int(request.headers.get("last-event-id") or after)

        async def stream():
            cursor = start
            while not await request.is_disconnected():
                rows = db.events(cursor)
                for row in rows:
                    cursor = row["seq"]
                    yield f"id: {cursor}\ndata: {js(row)}\n\n"
                if not rows:
                    await asyncio.sleep(0.2)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )

    @app.get("/api/usage")
    async def usage(before: str = ""):
        return db.all(
            "select * from usage where created<? order by created desc limit 100", before or "9999"
        )

    @app.get("/api/history")
    async def history(before: int = 0):
        rows = db.all(
            "select * from events where seq<? order by seq desc limit 120", before or 2**62
        )
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return rows[::-1]

    @app.get("/api/cycles/{cid}")
    async def cycle(cid: int, after: int = 0):
        return dict(
            require(db.one("select * from cycles where id=?", cid)),
            events=db.events(after, cid),
            usage=db.all("select * from usage where cycle=?", cid),
        )

    @app.get("/api/identities")
    async def identities(request: Request):
        return [
            {"id": k, "name": s.name, "type": s.type}
            for k, s in cfg.senders.items()
            if request.state.role in ("admin", "sender:" + k)
        ]

    @app.post("/api/messages")
    async def send(request: Request, msg: Message, idempotency_key: Short = Header()):
        who = cfg.senders.get(msg.sender_id)
        if db.size() > cfg.limits.max_db_mb * 1024**2:
            raise Budget("本地容量不足")
        if not who or request.state.role not in ("admin", "sender:" + msg.sender_id):
            raise HTTPException(403, "身份未授权")
        row, new = db.inbox(msg.sender_id, who, msg.content, idempotency_key)
        return JSONResponse(
            dict(
                message_id=row["id"], received_at=row["received"], pending=row["processed"] is None
            ),
            201 if new else 200,
        )

    @app.get("/api/messages")
    async def messages(request: Request, sender: str = "", cursor: int = Query(0, ge=0)):
        role = request.state.role
        if role.startswith("sender:"):
            sender = role[7:]
        return db.all(
            """select * from (select id,sender,content,received as time,processed,'in' direction,null reply_to,
            exists(select 1 from outbox where reply_to=inbox.id) replied, 'incoming' as kind
            from inbox union all
            select id,recipient,content,created,cycle,'out',reply_to,0,
            case when reply_to is not null then 'reply'
                 when exists(select 1 from inbox where processed=o.cycle and sender=o.recipient)
                 then 'standalone' else 'proactive' end
            from outbox o)
            where (?='' or sender=?) order by time desc, id desc limit 50 offset ?""",
            sender,
            sender,
            cursor,
        )

    @app.get("/api/memories")
    async def memories(request: Request, archive: bool = False):
        params = dict(request.query_params)
        params.pop("archive", None)
        for k in ("cursor", "limit"):
            if k in params:
                params[k] = int(params[k])
        p = Search.model_validate(params).model_dump(by_alias=True)
        if p["query"] and cfg.embedding.provider != "local":
            if request.state.role != "admin":
                raise HTTPException(403, "在线检索需要开发者权限")
            cfg.validate_services()
        return await rt.memory.search(p, archive=archive)

    @app.get("/api/memories/{mid}")
    async def memory(mid: str):
        return decode(
            require(
                db.one(
                    "select m.*,cycle from memories m join heads h on h.id=m.head where m.id=?", mid
                )
            )
        )

    @app.get("/api/memories/{mid}/recalls")
    async def recalls(mid: str):
        return db.all(
            "select distinct r.* from recalls r,json_each(r.results) j where json_extract(j.value,'$.id')=? order by created desc",
            mid,
        )

    @app.get("/api/wiki")
    async def wiki(query: str = "", archive: bool = False):
        return [
            w
            for w in db.wiki(archive=archive)
            if query.casefold() in (w["title"] + w["markdown"]).casefold()
        ]

    def revisions(pid, archive):
        return [w for w in db.wiki(True, archive) if w["page_id"] == pid]

    @app.get("/api/wiki/{pid}")
    async def page(pid: str, revision: str = "", archive: bool = False):
        w = require(
            next(
                (w for w in revisions(pid, archive) if not revision or w["revision"] == revision),
                None,
            )
        )
        return dict(w, links=links(w["markdown"]))

    @app.get("/api/wiki/{pid}/versions")
    async def versions(pid: str, archive: bool = False):
        return [dict(r, rendered=renderer.render(r["markdown"])) for r in revisions(pid, archive)]

    @app.get("/api/wiki/{pid}/diff")
    async def wiki_diff(pid: str, a: str, b: str, archive: bool = False):
        return {
            "diff": diff(
                (await page(pid, a, archive))["markdown"], (await page(pid, b, archive))["markdown"]
            )
        }

    @app.get("/api/wiki-links")
    async def aliases(archive: bool = False):
        names = {}
        for w in db.wiki(True, archive):
            names.setdefault(w["title"], w["page_id"])
        return names

    @app.get("/api/identity")
    async def identity():
        return db.prompt()

    @app.get("/api/identity/versions")
    async def prompts():
        return [
            decode(r)
            for r in db.all("""select p.*,h.id head,h.cycle,v.id visible from prompts p
          join heads h on h.prompt=p.version left join visible v on h.id=v.id
          where h.id=(select min(id) from heads where prompt=p.version) order by version desc""")
        ]

    @app.get("/api/identity/diff")
    async def prompt_diff(a: int, b: int):
        return {"diff": diff(require(db.prompt(a))["body"], require(db.prompt(b))["body"])}

    @app.get("/api/checkpoints")
    async def checkpoints(before: int = 0):
        return db.all(
            "select h.*, v.id visible from heads h left join visible v on h.id=v.id where h.id<? order by h.id desc limit 100",
            before or 2**62,
        )

    @app.post("/api/restores/preview")
    async def preview(req: Restore):
        if not (req.checkpoint_id if req.mode == "full" else req.prompt_version):
            raise ValueError("请选择目标")
        if rt.task and not rt.task.done():
            raise Conflict("请等待本轮结束")
        p = req.model_dump()
        info = db.restore(p)
        token = uid()
        if len(previews) > 128:
            previews.clear()
        previews[token] = p
        return dict(info, preview=token)

    @app.post("/api/restores")
    async def restore(req: Restore, idempotency_key: Short = Header(), x_preview: Short = Header()):
        p = req.model_dump()
        if previews.get(x_preview) != p and not db.one(
            "select 1 from restores where idem=?", idempotency_key
        ):
            raise Conflict("请重新预览")
        result = db.restore(p, idempotency_key)
        previews.pop(x_preview, None)
        return result

    app.mount("/", StaticFiles(directory=ROOT / "observer", html=True))
    return app

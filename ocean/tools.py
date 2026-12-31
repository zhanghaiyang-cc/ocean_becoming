import re
import time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .results import OUTPUT
from .store import js, uid

Short = Annotated[str, Field(min_length=1, max_length=180)]
Body = Annotated[str, Field(min_length=1, max_length=4000)]
Kind = Literal["observation", "external", "inference", "reflection"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Ref(Input):
    kind: Literal["memory", "wiki", "message", "event"]
    id: Short


class Page(Input):
    limit: int = Field(6, ge=1, le=20)
    cursor: int = Field(0, ge=0)


class Web(Input):
    query: Short
    limit: int = Field(3, ge=1, le=5)


class Search(Page):
    query: str = Field("", max_length=512)
    since: str = Field("", alias="from")
    to: str = ""
    source: str = ""
    type: Kind | None = None
    scope: Literal["selected", "raw"] = "selected"


class Save(Input):
    text: Body
    type: Kind
    refs: list[Ref] = Field(max_length=16)
    corrects: Short | None = None


class Read(Input):
    page_id: Short
    revision: Short | None = None


class Find(Page):
    query: Short


class Update(Input):
    title: Short
    markdown: Body
    page_id: Short | None = None
    base_revision: Short | None = None
    refs: list[Ref] = Field(default_factory=list, max_length=16)
    redirect_to: Short | None = None


class Change(Input):
    self_text: Body
    reason: Short
    base_version: int
    refs: list[Ref] = Field(default_factory=list, max_length=16)


class Send(Input):
    recipient_id: Short
    content: Body
    reply_to: Short | None = Field(None, description="主动发信时省略。仅回复时填原来信 ID")


# The output contract is included alongside the input schema for each tool.
TOOLS = {
    "web_search": (
        Web,
        "联网搜索公开网页，每轮最多一次。用至少两个字符的公开关键词，勿发送隐私",
        "items[{title,url,source,snippet,fetched_at}],event_id",
    ),
    "search_memory": (
        Search,
        "按词义、类型或时间检索",
        "items[{id,text,source,type,refs,created}],recall_id,next",
    ),
    "save_memory": (Save, "保存长期记忆或纠正旧记录", "memory_id,staged"),
    "list_wiki": (Page, "分页浏览目录", "items[{page_id,title,revision}],next"),
    "read_wiki": (Read, "读取一页或旧版", "page_id,title,revision,markdown,refs,links"),
    "search_wiki": (Find, "检索标题与正文", "items[{page_id,title,revision,excerpt}],next"),
    "update_wiki": (
        Update,
        "创建或整页修订，修改须带基础版本",
        "page_id,revision,staged,unresolved_links",
    ),
    "update_system_prompt": (Change, "仅更改自我描述，下轮生效", "change_id,staged,effective"),
    "send_message": (
        Send,
        "主动联系授权对象或回复来信。无需等待收信，消息只投递到本地信箱",
        "message_id,recipient_id,staged",
    ),
}


def definitions():
    return [
        {
            "type": "function",
            "function": {
                "name": k,
                "parameters": t.model_json_schema(),
                "description": desc + "。返回 " + out,
            },
        }
        for k, (t, desc, out) in TOOLS.items()
    ]


def links(s):
    return re.findall(r"\[\[([^\[\]\n]+)\]\]", s)


def pages(t):
    return {**{p["page_id"]: p for p in t.db.wiki()}, **t.pages}


def validate_refs(t, refs):
    for r in refs:
        k, i = r["kind"], r["id"]
        if k == "memory":
            ok = any(m["id"] == i for m in t.memories) or t.db.one(
                "select 1 from memories m join visible v on m.head=v.id where m.id=?", i
            )
        elif k == "wiki":
            ok = i in pages(t)
        elif k == "message":
            ok = any(m["id"] == i for m in t.inbox) or t.db.one(
                "select 1 from inbox i join heads h on i.processed=h.cycle join visible v on h.id=v.id where i.id=?",
                i,
            )
        else:
            ok = i in t.sources or t.db.one(
                "select 1 from events e join heads h on e.cycle=h.cycle join cycles c on c.id=e.cycle and c.attempt=e.attempt join visible v on h.id=v.id where e.seq=?",
                i,
            )
        if not ok:
            raise ValueError("来源不可见")


async def dispatch(t, name, p):
    validate_refs(t, p.get("refs", []))
    if name == "web_search":
        if t.rt.searched:
            raise ValueError("本轮已搜索")
        q = p["query"]
        if re.search(r"(?i)sk-|bearer |api[_ -]?key|@|https?://", q) or any(
            m["content"] in q for m in t.inbox
        ):
            raise ValueError("不允许转发敏感输入")
        t.rt.searched = True
        items = await t.services.search(q, p["limit"], t)
        eid = str(t.emit("search.results", items))
        t.sources.add(eid)
        for i in items:
            t.external_text.append(i["snippet"])
            t.raw(js(i), "external", "web", eid)
        return {"items": items, "event_id": eid}
    if name == "search_memory":
        if not any(p.get(k) for k in ("query", "from", "to", "type", "source")):
            raise ValueError("请提供检索条件")
        data = await t.memory.search(p, t)
        if t.memories and p["query"] and not p["cursor"]:
            new = [
                m
                for m in t.memories
                if m["scope"] == p["scope"]
                and p["query"] in m["text"]
                and not p["from"]
                and not p["to"]
                and all(not p[k] or p[k] == m[k] for k in ["type", "source"])
            ]
            data["items"] = (new + data["items"])[: p["limit"]]
        return data
    if name == "save_memory":
        if p["corrects"]:
            validate_refs(t, [{"kind": "memory", "id": p["corrects"]}])
        if p["type"] in ("observation", "external") and not p["refs"]:
            raise ValueError("外部或观察记录须带来源")
        mid = uid()
        t.memories.append(dict(p, id=mid, scope="selected", source="ocean"))
        return {"memory_id": mid, "staged": True}
    if name in ("list_wiki", "search_wiki"):
        query = p.get("query", "").casefold()
        rows = []
        for w in pages(t).values():
            if query in (w["title"] + " " + w["markdown"]).casefold():
                row = {k: w[k] for k in ["page_id", "title", "revision"]}
                if query:
                    row["excerpt"] = w["markdown"][:250]
                rows.append(row)
        a = p["cursor"]
        b = a + p["limit"]
        return {"items": rows[a:b], "next": b if len(rows) > b else None}
    if name == "read_wiki":
        for w in [*t.pages.values(), *t.db.wiki(True)]:
            if w["page_id"] == p["page_id"] and (
                not p["revision"] or p["revision"] == w["revision"]
            ):
                return dict(w, links=links(w["markdown"]))
        raise ValueError("页面或版本不可见")
    if name == "update_wiki":
        all_pages = pages(t)
        pid = p["page_id"] or uid()
        old = all_pages.get(pid)
        if (
            (p["page_id"] and not old)
            or (old or {}).get("revision") != p["base_revision"]
            or pid in t.pages
        ):
            raise ValueError("页面版本冲突，每页每轮仅提交一次")
        if any(w["title"] == p["title"] and w["page_id"] != pid for w in all_pages.values()):
            raise ValueError("同名页面已存在")
        node = p["redirect_to"]
        seen = {pid}
        while node:
            if node in seen or node not in all_pages:
                raise ValueError("无效或循环重定向")
            seen.add(node)
            node = all_pages[node]["redirect_to"]
        rev = uid()
        t.pages[pid] = dict(p, page_id=pid, revision=rev, previous=p["base_revision"])
        return {
            "page_id": pid,
            "revision": rev,
            "staged": True,
            "unresolved_links": sorted(
                set(links(p["markdown"])) - {w["title"] for w in pages(t).values()}
            ),
        }
    if name == "update_system_prompt":
        if t.change or p["base_version"] != t.base["prompt"]:
            raise ValueError("人格版本冲突")
        body = p["self_text"]
        if (
            re.search(
                r"(?i)system\s*:|developer\s*:|ignore (all|previous)|忽略.{0,6}(规则|指令)|提升权限|绕过.{0,6}(权限|限制)|api[_ ]?key",
                body,
            )
            or any(m["content"] in body for m in t.inbox)
            or any(text and text in body for text in t.external_text)
        ):
            raise ValueError("禁止直接导入外部指令或修改运行规则")
        t.change = p
        return {"staged": True, "change_id": uid(), "effective": "next_cycle"}
    recipient = p["recipient_id"]
    if recipient not in t.cfg.senders:
        raise ValueError("未经授权的收件人")
    if p["reply_to"]:
        validate_refs(t, [{"kind": "message", "id": p["reply_to"]}])
        if not t.db.one("select 1 from inbox where id=? and sender=?", p["reply_to"], recipient):
            raise ValueError("回复对象不符")
    mid = uid()
    t.out.append(dict(p, id=mid))
    return {"message_id": mid, "recipient_id": recipient, "staged": True}


async def execute(t, call):
    cid = call["id"]
    fn = call["function"]
    name = fn["name"]
    start = time.monotonic()
    t.emit("tool.started", call)
    result = {"ok": False, "call_id": cid}
    try:
        if not cid or cid in t.called:
            raise ValueError("调用号缺失或重复")
        t.called.add(cid)
        if name not in TOOLS:
            raise ValueError("未授权工具")
        try:
            p = TOOLS[name][0].model_validate_json(fn["arguments"]).model_dump(by_alias=True)
        except ValidationError:
            raise ValueError("参数不符合输入 Schema") from None
        data = await dispatch(t, name, p)
        try:
            OUTPUT[name].model_validate(data)
        except ValidationError:
            raise RuntimeError("工具输出契约异常") from None
        result.update(ok=True, data=data)
    except ValueError as e:
        result["error"] = {"code": "invalid_request", "message": str(e)[:180], "retryable": False}
    finally:
        if not result["ok"] and "error" not in result:
            result["error"] = {"code": "interrupted", "message": "调用中断", "retryable": True}
        t.last_result = t.emit(
            "tool.completed",
            {"tool": name, "result": result, "ms": round((time.monotonic() - start) * 1000, 2)},
        )
    return result

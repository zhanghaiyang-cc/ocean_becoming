import asyncio
import json
import random
from datetime import UTC, datetime, timedelta

from . import enhanced_search
from .store import now, uid


class Budget(Exception):
    pass


class Retry(Exception):
    pass


class ServiceError(Exception):
    pass


class Services:
    def __init__(self, cfg, db, client):
        self.cfg, self.db, self.client = cfg, db, client

    def totals(self, since=""):
        return self.db.one(
            """select count(*) calls, coalesce(sum(input+output),0) tokens,
        coalesce(sum(case when state='settled' then amount else 0 end),0) cost,
        coalesce(sum(case when state!='settled' then amount else 0 end),0) reserved,
        coalesce(sum(kind='search'),0) searches from usage where created>=?""",
            since,
        )

    async def slot(self, cancelled=None):
        limit = self.cfg.limits.requests_per_minute
        while True:
            t = datetime.now(UTC)
            row = self.db.one(
                "select count(*) n,min(created) first from usage where created>?",
                (t - timedelta(seconds=60)).isoformat(timespec="milliseconds"),
            )
            if row["n"] < limit or (cancelled and cancelled()):
                return
            await asyncio.sleep(
                min(0.5, max(0.01, 60 - (t - datetime.fromisoformat(row["first"])).total_seconds()))
            )

    async def reserve(self, kind, provider, maximum, turn):
        await self.slot()
        lim = self.cfg.limits
        totals = self.totals(now()[:10])
        if (
            totals["calls"] >= lim.daily_requests
            or totals["reserved"] + totals["cost"] + maximum > lim.daily_usd
        ):
            raise Budget("今日请求数或费用达到上限")
        if kind == "search" and totals["searches"] >= lim.searches_per_day:
            raise Budget("已达今日搜索上限")
        rid = uid()
        with self.db.db:
            self.db.run(
                "insert into usage values(?,?,?,?,?,?,'reserved',?,0,0)",
                (
                    rid,
                    turn.id if turn else None,
                    turn.attempt if turn else None,
                    kind,
                    provider,
                    now(),
                    maximum,
                ),
            )
        return rid

    def settle(self, rid, cost, inp=0, out=0, state="settled"):
        with self.db.db:
            self.db.run(
                "update usage set amount=?,input=?,output=?,state=? where id=?",
                (cost, inp, out, state, rid),
            )

    def headers(self, kind):
        key = self.cfg.key(kind)
        return {"Authorization": "Bearer " + key} if key else {}

    def check(self, r):
        if r.status_code == 429 or r.status_code >= 500:
            raise Retry(f"服务返回 {r.status_code}")
        if not r.is_success:
            raise ServiceError(f"服务返回 {r.status_code}，请检查配置")

    def mcp_check(self, r):
        if r.status_code == 401:
            raise ServiceError(
                "百炼拒绝了该 API Key（401），请确认使用的是百炼通用或工作空间 Key，而非 sk-sp- 前缀的 Token Plan Key"
            )
        self.check(r)

    async def post(self, kind, provider, url, body, amount, turn):
        rid = await self.reserve(kind, provider, amount, turn)
        try:
            async with self.client.stream(
                "POST", url, json=body, headers=self.headers(kind.upper())
            ) as r:
                self.check(r)
                data = bytearray()
                async for part in r.aiter_bytes():
                    data.extend(part)
                    if len(data) > 4_000_000:
                        raise ServiceError("服务响应过大")
                obj = json.loads(data)
            tokens = int(obj.get("usage", {}).get("prompt_tokens", 0))
            if tokens < 0:
                raise ServiceError("无效计费数据")
            if kind == "embedding" and tokens:
                amount = tokens * self.cfg.embedding.input_per_million / 1e6
            self.settle(rid, amount, tokens)
            return obj
        except BaseException:
            self.settle(rid, amount, state="unknown")
            raise

    async def search(self, query, limit, turn):
        s = self.cfg.search
        if s.provider == "disabled":
            raise ValueError("搜索服务未启用")
        if s.provider == "bailian":
            if len(query) < 2:
                raise ValueError("百炼搜索关键词至少需要两个字符")
            key = self.cfg.key("search")
            if not key:
                raise ValueError("请检查百炼 API Key 或本机 MCP 配置")
            rid = await self.reserve("search", s.provider, s.per_request, turn)
            try:
                results = await enhanced_search.search(self.client, key, query, self.mcp_check)
            except BaseException:
                self.settle(rid, s.per_request, state="unknown")
                raise
            self.settle(rid, s.per_request)
        else:
            r = await self.post(
                "search",
                s.provider,
                s.url,
                {"query": query, "max_results": limit},
                s.per_request,
                turn,
            )
            results = r["results"]
        return [
            dict(
                title=str(i.get("title", ""))[:200],
                url=str(i["url"])[:1500],
                source=str(i.get("source", s.provider))[:100],
                snippet=str(i.get("content", i.get("snippet", "")))[:600],
                fetched_at=now(),
            )
            for i in results[:limit]
            if str(i.get("url", "")).startswith(("https://", "http://"))
        ]

    async def demo(self, turn):
        # Deterministic, clearly labelled fixture. No model inference or real delivery.
        text = "离线演示 · 本轮未调用模型，保留当前状态。"
        if turn.inbox:
            text = f"离线演示 · 已读取 {len(turn.inbox)} 条消息，本轮不回复。"
        for i in range(0, len(text), 3):
            await asyncio.sleep(0.23)
            turn.emit("text.delta", text[i : i + 3])
        return text, []

    async def generate(self, messages, tools, turn):
        m = self.cfg.model
        if m.provider == "demo":
            return await self.demo(turn)
        body = dict(model=m.name, messages=messages, stream=True)
        body[m.output_field] = m.output
        if tools:
            body["tools"] = tools
        if m.stream_usage:
            body["stream_options"] = {"include_usage": True}
        maximum = (m.context * m.input_per_million + m.output * m.output_per_million) / 1e6
        rid = await self.reserve("model", m.name, maximum, turn)
        usage = None
        calls = {}
        text = ""
        done = False
        size = 0
        try:
            async with self.client.stream(
                "POST",
                m.base_url.rstrip("/") + "/chat/completions",
                headers=self.headers("MODEL"),
                json=body,
            ) as r:
                self.check(r)
                async for line in r.aiter_lines():
                    size += len(line)
                    if size > 4_000_000:
                        raise ServiceError("流式响应过大")
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    obj = json.loads(data)
                    if obj.get("usage"):
                        usage = obj["usage"]
                    if not obj.get("choices"):
                        continue
                    choice = obj["choices"][0]
                    d = choice.get("delta", {})
                    if d.get("content"):
                        text += d["content"]
                        turn.emit("text.delta", d["content"])
                    if isinstance(d.get("reasoning_summary"), str):
                        turn.emit("reasoning.summary", d["reasoning_summary"])
                    for tc in d.get("tool_calls", []):
                        c = calls.setdefault(
                            tc["index"],
                            {
                                "id": "",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            },
                        )
                        c["id"] += tc.get("id") or ""
                        for k in ("name", "arguments"):
                            c["function"][k] += tc.get("function", {}).get(k) or ""
                    if choice.get("finish_reason") in ("stop", "tool_calls"):
                        done = True
            if not done:
                raise Retry("流式响应未完整结束")
            if usage and "prompt_tokens" in usage and "completion_tokens" in usage:
                inp, out = int(usage["prompt_tokens"]), int(usage["completion_tokens"])
                if min(inp, out) < 0:
                    raise ServiceError("无效计费数据")
                self.settle(
                    rid, (inp * m.input_per_million + out * m.output_per_million) / 1e6, inp, out
                )
            else:
                self.settle(rid, maximum, state="estimated")
            return text, [calls[k] for k in sorted(calls)]
        except BaseException:
            self.settle(rid, maximum, state="unknown")
            raise


def backoff(n):
    return min(15, 2**n) + random.random()

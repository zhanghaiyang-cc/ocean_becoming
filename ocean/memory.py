import hashlib
import re

import numpy as np

from .store import decode, js, now, uid


def features(text):
    """Offline lexical fallback, intentionally not advertised as semantic."""
    a = np.zeros(1024, dtype=np.float32)
    s = re.sub(r"\s+", "", text.casefold())
    for token in list(s) + [s[i : i + 2] for i in range(len(s) - 1)]:
        a[
            int.from_bytes(hashlib.blake2s(token.encode(), digest_size=2).digest(), "little")
            % len(a)
        ] += 1
    return a


class Memory:
    def __init__(self, services):
        self.s = services
        self.db = services.db
        c = services.cfg.embedding
        self.model = f"{c.provider}/{c.name}/{c.base_url}"

    async def embed(self, texts, turn):
        e = self.s.cfg.embedding
        if e.provider == "local":
            vecs = [features(t) for t in texts]
        else:
            amount = sum(len(t.encode()) + 8 for t in texts) * e.input_per_million / 1e6
            r = await self.s.post(
                "embedding",
                e.name,
                e.base_url.rstrip("/") + "/embeddings",
                {"input": texts, "model": e.name},
                amount,
                turn,
            )
            vecs = [
                np.array(v["embedding"], dtype=np.float32)
                for v in sorted(r["data"], key=lambda v: v["index"])
            ]
        if len(vecs) != len(texts) or any(
            v.ndim != 1 or not v.size or not np.isfinite(v).all() for v in vecs
        ):
            raise ValueError("嵌入结果格式错误")
        return [v / max(float(np.linalg.norm(v)), 1e-10) for v in vecs]

    async def index(self, turn=None):
        rows = self.db.all(
            """select m.id,m.text from memories m join visible h on m.head=h.id
          left join vectors v on m.id=v.id and v.model=? where v.id is null
          order by m.scope desc,m.rowid limit 16""",
            self.model,
        )
        if not rows:
            return 0
        vecs = await self.embed([r["text"] for r in rows], turn)
        with self.db.db:
            self.db.db.executemany(
                "insert or replace into vectors values(?,?,?)",
                [(r["id"], self.model, v.tobytes()) for r, v in zip(rows, vecs)],
            )
        return len(rows)

    async def search(self, params, turn=None, archive=False):
        p = params
        query = p.get("query", "")
        scope = p.get("scope", "selected")
        q = "select m.*,h.cycle,v.vec from memories m join heads h on m.head=h.id "
        if not archive:
            q += "join visible a on a.id=m.head "
        q += "left join vectors v on m.id=v.id and v.model=? where m.scope=? "
        args = [self.model, scope]
        for k, col in [
            ("from", "created>="),
            ("to", "created<="),
            ("source", "source="),
            ("type", "type="),
        ]:
            if p.get(k):
                q += "and m." + col + "? "
                args.append(p[k])
        if turn:
            q += "and not exists(select 1 from memories newer join visible b on newer.head=b.id where newer.corrects=m.id) "
        q += "order by m.rowid desc"
        vec = (await self.embed([query], turn))[0] if query else None
        matches = []
        seen = set()
        offset = p.get("cursor", 0)
        limit = p.get("limit", 10)
        for r in self.db.run(q, args):
            row = dict(r)
            blob = row.pop("vec")
            if query:
                score = 1.0 if query.casefold() in row["text"].casefold() else 0
                if blob and len(blob) == vec.nbytes:
                    score = max(score, float(np.frombuffer(blob, dtype=np.float32) @ vec))
                if score <= 0:
                    continue
                row["score"] = round(score, 5)
            if turn and row["text"] in seen:
                continue
            seen.add(row["text"])
            matches.append(decode(row))
            if not query and len(matches) > offset + limit:
                break
        if query:
            matches.sort(key=lambda r: -r["score"])
        items = matches[offset : offset + limit]
        rid = uid()
        if turn or query:
            with self.db.db:
                self.db.run(
                    "insert into recalls values(?,?,?,?,?)",
                    (
                        rid,
                        turn.id if turn else None,
                        js(p),
                        js([{"id": i["id"], "score": i.get("score")} for i in items]),
                        now(),
                    ),
                )
        return {
            "items": items,
            "recall_id": rid,
            "next": offset + limit if len(matches) > offset + limit else None,
        }

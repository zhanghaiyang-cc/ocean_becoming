import json
import os
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

from .prompts import SELF


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def uid():
    return uuid.uuid4().hex


def js(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def decode(row):
    if row and "refs" in row:
        row["refs"] = json.loads(row["refs"])
    return row


class Conflict(ValueError):
    pass


class Store:
    """Single event loop. Never await inside a transaction."""

    def __init__(self, path):
        self.path = Path(path)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.run = self.db.execute
        if self.run("PRAGMA user_version").fetchone()[0] > 1:
            raise ValueError("数据库版本过新")
        if self.run("pragma quick_check").fetchone()[0] != "ok":
            raise ValueError("数据库检查失败")
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text())
        with self.db:
            if not self.state():
                self.run(
                    "insert into prompts values(1,?,?,?, ?,null,'[]')",
                    (SELF, "初始自我定义", "developer", now()),
                )
                self.run("insert into heads values(1,null,null,1,'',?,'origin')", (now(),))
                self.run("insert into visible values(1)")
                self.run("insert into runtime values(?,1,'Stopped',null,0,null,'')", (uid(),))
            self.run("update usage set state='unknown' where state='reserved'")
            for row in self.all("select * from cycles where outcome='active'"):
                self.event("cycle.interrupted", {"base": row["base"]}, row["id"], row["attempt"])
                self.run(
                    "update cycles set outcome='interrupted',ended=? where id=?", (now(), row["id"])
                )

    def one(self, q, *args):
        r = self.run(q, args).fetchone()
        return dict(r) if r else None

    def all(self, q, *args):
        return [dict(r) for r in self.run(q, args)]

    def state(self):
        return self.one("select * from runtime")

    def head(self, id=None):
        return self.one("select * from heads where id=?", id or self.state()["head"])

    def prompt(self, v=None):
        return decode(self.one("select * from prompts where version=?", v or self.head()["prompt"]))

    def event(self, kind, data, cycle=None, attempt=0):
        return self.run(
            "insert into events(cycle,attempt,time,kind,payload) values(?,?,?,?,?)",
            (cycle, attempt, now(), kind, js(data)),
        ).lastrowid

    def events(self, after, cycle=None):
        rows = self.all(
            "select * from events where seq>? "
            + ("and cycle=? " if cycle else "")
            + "order by seq limit 200",
            after,
            *([cycle] if cycle else []),
        )
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return rows

    def inbox(self, sender, who, content, key):
        r = self.one("select * from inbox where sender=? and idem=?", sender, key)
        if r:
            if r["content"] != content:
                raise Conflict("同一请求键对应不同消息")
            return r, False
        with self.db:
            mid = uid()
            self.run(
                "insert into inbox(id,sender,name,type,content,received,idem) values(?,?,?,?,?,?,?)",
                (mid, sender, who.name, who.type, content, now(), key),
            )
            self.event("message.received", {"id": mid, "sender": sender, "content": content})
        return self.one("select * from inbox where id=?", mid), True

    def wiki(self, history=False, archive=False):
        q = (
            "select w.* from wiki w "
            + ("" if archive else "join visible v on w.head=v.id ")
            + "order by w.head desc"
        )
        seen = set()
        rows = []
        for r in self.run(q):
            if not history and r["page_id"] in seen:
                continue
            seen.add(r["page_id"])
            rows.append(decode(dict(r)))
        return rows

    def new_prompt(self, body, reason, actor, refs, source=None):
        return self.run(
            "insert into prompts(body,reason,actor,created,restored_from,refs) values(?,?,?,?,?,?)",
            (body, reason, actor, now(), source, js(refs)),
        ).lastrowid

    def restore(self, req, key=None):
        if key:
            old = self.one("select * from restores where idem=?", key)
            if old:
                if json.loads(old["request"]) != req:
                    raise Conflict("请求键已使用")
                return json.loads(old["result"])
        s = self.state()
        if s["desired"] not in ("Paused", "Stopped") or self.one(
            "select 1 from cycles where outcome='active'"
        ):
            raise Conflict("请先暂停或停止并等待本轮结束")
        if req["expected_head"] != s["head"]:
            raise Conflict("检查点已变更")
        full = req["mode"] == "full"
        target = self.head(req["checkpoint_id"] if full else s["head"])
        if not target:
            raise ValueError("检查点不存在")
        src = self.prompt(target["prompt"] if full else req["prompt_version"])
        if not src:
            raise ValueError("人格版本不存在")
        ancestry = {
            r["id"]
            for r in self.all(
                """with recursive path(id) as
            (select ? union all select parent from heads join path using(id) where parent is not null) select * from path""",
                target["id"],
            )
        }
        current = {r["id"] for r in self.all("select id from visible")}
        diff = ancestry.symmetric_difference(current)
        result = {
            "before": s["head"],
            "parent": target["id"],
            "source_version": src["version"],
            "mode": req["mode"],
            "hidden": sum(
                r["n"]
                for r in self.all(
                    "select head,count(*) n from memories where scope='selected' group by head"
                )
                if r["head"] in current - ancestry
            ),
            "pages": len(
                {
                    r["page_id"]
                    for r in self.all("select head,page_id from wiki")
                    if r["head"] in diff
                }
            ),
            "pending": self.one("select count(*) n from inbox where processed is null")["n"],
        }
        if not key:
            return result
        with self.db:
            v = self.new_prompt(src["body"], req["reason"], "developer", [], src["version"])
            h = self.run(
                "insert into heads(parent,prompt,summary,created,action) values(?,?,?,?,?)",
                (target["id"], v, target["summary"], now(), req["mode"]),
            ).lastrowid
            self.run("delete from visible")
            self.db.executemany("insert into visible values(?)", [(i,) for i in ancestry | {h}])
            self.run("update runtime set head=?", (h,))
            result.update(head=h, version=v, reason=req["reason"])
            self.run("insert into restores values(?,?,?,?)", (key, js(req), js(result), now()))
            self.event("restore.completed", result)
        return result

    def commit(self, turn, summary, duration):
        with self.db:
            if self.state()["head"] != turn.base["id"]:
                raise Conflict("基础版本过期")
            v = turn.base["prompt"]
            if turn.change:
                c = turn.change
                v = self.new_prompt(c["self_text"], c["reason"], "ocean", c["refs"])
            h = self.run(
                "insert into heads(parent,cycle,prompt,summary,created,action) values(?,?,?,?,?,'cycle')",
                (turn.base["id"], turn.id, v, summary[:1800], now()),
            ).lastrowid
            self.run("insert into visible values(?)", (h,))
            for m in turn.memories:
                self.run(
                    "insert into memories values(?,?,?,?,?,?,?,?,?)",
                    (
                        m["id"],
                        h,
                        m["text"],
                        m["type"],
                        m["source"],
                        now(),
                        js(m["refs"]),
                        m["scope"],
                        m.get("corrects"),
                    ),
                )
            for w in turn.pages.values():
                self.run(
                    "insert into wiki values(?,?,?,?,?,?,?,?,?)",
                    (
                        w["revision"],
                        w["page_id"],
                        w["title"],
                        w["markdown"],
                        h,
                        now(),
                        js(w["refs"]),
                        w["redirect_to"],
                        w["previous"],
                    ),
                )
            for m in turn.out:
                if m["recipient_id"] not in turn.cfg.senders:
                    raise Conflict("收件人未授权")
                self.run(
                    "insert into outbox values(?,?,?,?,?,?)",
                    (m["id"], m["recipient_id"], m["reply_to"], m["content"], now(), turn.id),
                )
                self.event(
                    "message.sent",
                    {"id": m["id"], "recipient_id": m["recipient_id"], "reply_to": m["reply_to"]},
                    turn.id,
                    turn.attempt,
                )
            for m in turn.inbox:
                if not self.run(
                    "update inbox set processed=? where id=? and processed is null",
                    (turn.id, m["id"]),
                ).rowcount:
                    raise Conflict("消息已处理")
            self.run("update runtime set head=?", (h,))
            self.run(
                "update cycles set outcome='committed',ended=?,duration=? where id=?",
                (now(), duration, turn.id),
            )
            self.event(
                "cycle.committed",
                {
                    "head": h,
                    "version": v,
                    "seconds": round(duration, 3),
                    "sent": len(turn.out),
                    "received": len(turn.inbox),
                    "wiki": len(turn.pages),
                    "saved": sum(m["scope"] == "selected" for m in turn.memories),
                },
                turn.id,
                turn.attempt,
            )

    def size(self):
        return sum(
            os.path.getsize(p) for p in [self.path, Path(str(self.path) + "-wal")] if p.exists()
        )

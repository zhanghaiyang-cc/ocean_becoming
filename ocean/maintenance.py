"""Local operator only. Run with the server stopped."""

import argparse
import asyncio
import os
import sqlite3
from pathlib import Path

import httpx
from filelock import FileLock

from .config import ROOT, Settings
from .runtime import Runtime
from .settings import Preferences
from .store import Store


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["backup", "reindex", "verify"])
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--reset", action="store_true", help="Recompute this embedding model's vectors"
    )
    args = parser.parse_args()
    cfg = Settings.read()
    folder = Path(os.getenv("OCEAN_DATA", ROOT / "data"))
    path = folder / "state.db"
    if not path.exists():
        parser.error("数据库不存在")
    with FileLock(folder / "runtime.lock", timeout=0):
        if args.action == "backup":
            if not args.output:
                parser.error("需要 --output 指定新文件")
            args.output.touch(exist_ok=False, mode=0o600)
            source = sqlite3.connect(path)
            dest = sqlite3.connect(args.output)
            try:
                source.backup(dest)
                if dest.execute("pragma integrity_check").fetchone()[0] != "ok":
                    raise ValueError("备份未通过完整性检查")
                print("已备份", args.output)
            finally:
                dest.close()
                source.close()
            return
        db = Store(path)
        try:
            if db.one("pragma integrity_check")["integrity_check"] != "ok" or db.all(
                "pragma foreign_key_check"
            ):
                raise ValueError("完整性检查失败")
            if args.action == "verify":
                print("完整性检查通过，检查点", db.head()["id"])
                return
            cfg = Preferences(folder, cfg).cfg
            cfg.validate_services(only="embedding")
            async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
                memory = Runtime(cfg, db, client).memory
                if args.reset:
                    with db.db:
                        db.run("delete from vectors where model=?", (memory.model,))
                count = 0
                while n := await memory.index():
                    count += n
                print("已索引", count, "条")
        finally:
            db.db.close()


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(main())

"""Per-individual service overrides. Only the administrator can read or update them."""

import asyncio
import json
import os
import secrets
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import httpx
from pydantic import Field, SecretStr, ValidationError

from . import enhanced_search
from .config import Embedding, Limits, Model, Search, Strict
from .memory import Memory
from .services import Budget, Retry, ServiceError, Services
from .store import Conflict
from .tools import definitions

SECTIONS = {"model": Model, "embedding": Embedding, "search": Search, "limits": Limits}
Section = Literal["model", "embedding", "search", "limits"]


class Edit(Strict):
    section: Section
    revision: str
    values: dict
    api_key: SecretStr | None = Field(None, max_length=4096)
    clear_key: bool = False


def endpoint(section):
    return getattr(section, "base_url", getattr(section, "url", "")).rstrip("/")


class Preferences:
    def __init__(self, directory: Path, base):
        self.path = directory / "services.local.json"
        self.revision = secrets.token_hex(12)
        self.overrides = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.cfg = base.model_copy(deep=True)
        for name, record in self.overrides.items():
            setattr(self.cfg, name, SECTIONS[name].model_validate(record["values"]))
            if "key" in record:
                self.cfg.set_key(name, record["key"])
            elif "key_endpoint" in record and record["key_endpoint"] != endpoint(
                getattr(base, name)
            ):
                self.cfg.set_key(name, "")

    def public(self):
        return {
            "revision": self.revision,
            "enhanced_search_url": enhanced_search.URL,
            "values": self.cfg.model_dump(include=set(SECTIONS)),
            "configured": {k: bool(self.cfg.key(k)) for k in SECTIONS if k != "limits"},
        }

    def candidate(self, edit):
        if self.revision != edit.revision:
            raise Conflict("设置已在其他页面修改，请刷新后重试")
        name = edit.section
        cfg = self.cfg.model_copy(deep=True)
        try:
            section = SECTIONS[name].model_validate(edit.values, strict=True)
        except ValidationError as exc:
            field = exc.errors()[0]["loc"][0]
            raise ValueError(f"请检查字段 {field} 的值和范围") from None
        record = {"values": section.model_dump()}
        if name == "search" and section.provider == "bailian":
            if edit.api_key or edit.clear_key:
                raise ValueError("百炼增强搜索使用全局 MCP 凭据")
            cfg.set_key(name, "")
            record["key"] = ""
        elif name != "limits":
            key = edit.api_key.get_secret_value().strip() if edit.api_key else ""
            if key and (not key.isascii() or not key.isprintable() or " " in key):
                raise ValueError("API Key 不得包含空格、换行或非 ASCII 字符")
            if key and edit.clear_key:
                raise ValueError("不能同时设置和清除密钥")
            previous = self.overrides.get(name, {})
            changed = endpoint(section) != endpoint(getattr(self.cfg, name))
            if key or edit.clear_key or changed or "key" in previous:
                # Never forward an existing key to a different endpoint.
                record["key"] = key if (key or changed or edit.clear_key) else previous["key"]
                cfg.set_key(name, record["key"])
            else:
                record["key_endpoint"] = endpoint(section)
        setattr(cfg, name, section)
        cfg.validate_services(only=name)
        return cfg, record

    def save(self, edit):
        cfg, record = self.candidate(edit)
        data = {**self.overrides, edit.section: record}
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as f:
                tmp = Path(f.name)
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except OSError:
            if tmp:
                tmp.unlink(missing_ok=True)
            raise ValueError("无法写入本地设置，请检查数据目录权限和剩余空间") from None
        self.cfg, self.overrides = cfg, data
        self.revision = secrets.token_hex(12)
        return cfg

    async def probe(self, edit, rt):
        if edit.section == "limits":
            raise ValueError("请选择要测试的服务")
        cfg, _ = self.candidate(edit)
        service = getattr(cfg, edit.section)
        if service.provider in ("demo", "disabled", "local"):
            raise ValueError("本地演示、字符索引和已关闭的服务无需联网测试")
        probe = Services(cfg, rt.db, rt.services.client)
        try:
            async with asyncio.timeout(30):
                if edit.section == "model":
                    # This is a single capped request. No history, tool execution or event recording.
                    cfg.model.output = min(cfg.model.output, 128)
                    turn = SimpleNamespace(id=None, attempt=None, emit=lambda *_: None)
                    await probe.generate(
                        [{"role": "user", "content": "Connection test. Reply OK."}],
                        definitions(),
                        turn,
                    )
                    return "模型已连接，已收到完整流式响应"
                if edit.section == "embedding":
                    vec = await Memory(probe).embed(["Ocean connection test"], None)
                    return f"嵌入服务已连接，向量维度 {len(vec[0])}"
                hits = await probe.search("ocean", 1, None)
                return f"搜索服务已连接，返回 {len(hits)} 条结果"
        except TimeoutError:
            raise ValueError("连接或等待请求额度超时，请稍后再试") from None
        except (Budget, ServiceError, Retry):
            raise
        except httpx.HTTPError:
            raise ValueError("无法连接服务，请核对地址、网络和证书") from None
        except (KeyError, IndexError, TypeError, AttributeError, ValueError):
            raise ValueError("响应格式无法识别，请检查接口协议和模型名称") from None

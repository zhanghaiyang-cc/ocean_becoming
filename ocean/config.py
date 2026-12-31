import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, PrivateAttr, SecretStr

from . import enhanced_search

ROOT = Path(__file__).resolve().parents[1]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Service(Strict):
    provider: Literal["openai", "local", "demo"]
    base_url: str
    name: str
    input_per_million: float | None = Field(None, ge=0)


class Model(Service):
    provider: Literal["openai", "demo"]
    output_per_million: float | None = Field(None, ge=0)
    context: PositiveInt
    output: PositiveInt
    stream_usage: bool = True
    output_field: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"


class Embedding(Service):
    provider: Literal["openai", "local"]


class Search(Strict):
    provider: Literal["disabled", "tavily", "generic", "bailian"]
    url: str
    per_request: float | None = Field(None, ge=0)


class Limits(Strict):
    daily_usd: float = Field(gt=0)
    requests_per_minute: PositiveInt
    daily_requests: PositiveInt
    searches_per_day: int = Field(ge=0)
    cycle_seconds: PositiveInt
    tools: PositiveInt
    model_calls: PositiveInt
    retries: int = Field(ge=0, le=8)
    messages: PositiveInt
    max_db_mb: PositiveInt


class Sender(Strict):
    name: str
    type: str
    token_env: str


class Settings(Strict):
    model: Model
    embedding: Embedding
    search: Search
    limits: Limits
    senders: dict[str, Sender]

    _keys: dict[str, SecretStr] = PrivateAttr(default_factory=dict)

    def key(self, name):
        name = name.lower()
        if name == "search" and self.search.provider == "bailian":
            return enhanced_search.api_key() if self.search.url == enhanced_search.URL else ""
        if name in self._keys:
            return self._keys[name].get_secret_value()
        return os.getenv(f"OCEAN_{name.upper()}_KEY", "")

    def set_key(self, name, value):
        self._keys[name.lower()] = SecretStr(value)

    @classmethod
    def read(cls):
        load_dotenv(ROOT / ".env")
        path = Path(os.getenv("OCEAN_CONFIG", ROOT / "config.local.yaml"))
        if not path.exists() and not os.getenv("OCEAN_CONFIG"):
            path = ROOT / "config.yaml"
        return cls.model_validate(yaml.safe_load(path.read_text()))

    def validate_services(self, only=None):
        if only in (None, "model") and self.model.output >= self.model.context:
            raise ValueError("输出上限须小于上下文窗口")
        for service, key in [
            (self.model, "MODEL"),
            (self.embedding, "EMBEDDING"),
            (self.search, "SEARCH"),
        ]:
            if only and key.lower() != only:
                continue
            if key != "SEARCH" and not service.name.strip():
                raise ValueError("请填写模型名称")
            address = service.url if key == "SEARCH" else service.base_url
            if service.provider in ("demo", "local", "disabled") and not address:
                continue
            try:
                url = urlsplit(address)
                _ = url.port
            except ValueError:
                raise ValueError("请检查服务地址与端口") from None
            local = url.hostname in ("localhost", "127.0.0.1", "::1")
            if (
                not url.hostname
                or url.username is not None
                or any(c.isspace() for c in address)
                or "\\" in address
                or url.query
                or url.fragment
                or not (url.scheme == "https" or local and url.scheme == "http")
            ):
                raise ValueError(f"{key} 地址须为 HTTPS 或本地 HTTP，不能含凭据或查询参数")
            if (
                key == "SEARCH"
                and service.provider not in ("bailian", "disabled")
                and address.rstrip("/") == enhanced_search.URL
            ):
                raise ValueError("该地址是百炼增强搜索 MCP 端点，请把服务类型选为「百炼增强搜索」")
            if service.provider in ("demo", "local", "disabled"):
                continue
            if (not local or service.provider == "bailian") and not self.key(key):
                if service.provider == "bailian":
                    raise ValueError("请检查百炼增强搜索地址、DASHSCOPE_API_KEY 或本机 MCP 配置")
                raise ValueError("请填写 API Key。服务地址变更后需要重新输入密钥")
            if (service.per_request if key == "SEARCH" else service.input_per_million) is None or (
                key == "MODEL" and self.model.output_per_million is None
            ):
                raise ValueError(f"{key} 未配置费率，免费服务请显式填写 0")

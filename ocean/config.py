import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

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
    provider: Literal["disabled", "tavily", "generic"]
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

    @classmethod
    def read(cls):
        load_dotenv(ROOT / ".env")
        path = Path(os.getenv("OCEAN_CONFIG", ROOT / "config.local.yaml"))
        if not path.exists() and not os.getenv("OCEAN_CONFIG"):
            path = ROOT / "config.yaml"
        return cls.model_validate(yaml.safe_load(path.read_text()))

    def validate_services(self):
        for service, key in [
            (self.model, "MODEL"),
            (self.embedding, "EMBEDDING"),
            (self.search, "SEARCH"),
        ]:
            if service.provider in ("demo", "local", "disabled"):
                continue
            url = urlsplit(service.url if key == "SEARCH" else service.base_url)
            local = url.hostname in ("localhost", "127.0.0.1", "::1")
            if (
                not url.hostname
                or url.username
                or url.query
                or url.fragment
                or not (url.scheme == "https" or local and url.scheme == "http")
            ):
                raise ValueError(f"{key} 地址须为 HTTPS 或本地 HTTP，不能含凭据或查询参数")
            if not local and not os.getenv("OCEAN_" + key + "_KEY"):
                raise ValueError(f"缺少 OCEAN_{key}_KEY")
            if (service.per_request if key == "SEARCH" else service.input_per_million) is None or (
                key == "MODEL" and self.model.output_per_million is None
            ):
                raise ValueError(f"{key} 未配置费率，免费服务请显式填写 0")

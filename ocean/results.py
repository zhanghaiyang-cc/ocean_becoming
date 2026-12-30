"""Validated successful tool results. The wrapper carries ok/call_id or a structured error."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class Result(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Hit(Result):
    url: str
    title: str
    snippet: str
    source: str
    fetched_at: str


class WebResult(Result):
    items: list[Hit]
    event_id: str


class Entry(BaseModel):
    id: str
    text: str
    type: str
    source: str
    refs: list[dict]


class MemoryResult(Result):
    items: list[Entry]
    recall_id: str
    next: int | None


class Staged(Result):
    staged: Literal[True]


class Saved(Staged):
    memory_id: str


class PageItem(Result):
    page_id: str
    revision: str
    title: str


class Match(PageItem):
    excerpt: str


class WikiList(Result):
    items: list[PageItem]
    next: int | None


class WikiSearch(Result):
    items: list[Match]
    next: int | None


class WikiRead(PageItem):
    markdown: str
    refs: list[dict]
    links: list[str]
    redirect_to: str | None
    previous: str | None
    head: int | None = None
    created: str | None = None
    base_revision: str | None = None


class Updated(Staged):
    page_id: str
    revision: str
    unresolved_links: list[str]


class Changed(Staged):
    change_id: str
    effective: Literal["next_cycle"]


class Sent(Staged):
    message_id: str
    recipient_id: str


OUTPUT = {
    "web_search": WebResult,
    "search_memory": MemoryResult,
    "save_memory": Saved,
    "list_wiki": WikiList,
    "search_wiki": WikiSearch,
    "read_wiki": WikiRead,
    "update_wiki": Updated,
    "update_system_prompt": Changed,
    "send_message": Sent,
}

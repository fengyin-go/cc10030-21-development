"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class BatchHandoverPayload(BaseModel):
    """到港日历多选后续挂靠、一次提交的批量交接请求。"""
    voyage_id: Any
    ports: list[dict[str, Any]] = Field(default_factory=list)


class TidalWindowPayload(BaseModel):
    """潮窗可用性试算：不写数据，只返回是否会与其它船冲突。"""
    port: str
    window_code: str | None = None

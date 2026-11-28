"""协作接口：到港日历、批量交接与潮窗试算。

这些接口承载跨模块编排动作，通用资源路由仍负责单模块的查询/登记/动作。
"""
from __future__ import annotations

from fastapi import APIRouter

from app.schemas import (
    ActionResult,
    BatchHandoverPayload,
    TidalWindowPayload,
)
from app.services import service_for
from app.services.cross_module import tidal_window_available, voyage_exists
from app.services.handover import HandoverService

router = APIRouter(prefix="/api", tags=["港次协作"])


@router.post("/port_call/batch-handovers", response_model=ActionResult)
def batch_handovers(payload: BatchHandoverPayload) -> ActionResult:
    """代理在到港日历多选一组后续挂靠，一次提交批量交接。"""
    service: HandoverService = service_for("handover")  # type: ignore[assignment]
    created, message = service.batch_handovers(payload.voyage_id, payload.ports)
    if created is None:
        return ActionResult(ok=False, message=message)
    ports = "、".join(str(item.get("挂靠港口", "")) for item in created)
    return ActionResult(
        ok=True,
        message=f"已批量交接 {len(created)} 个港次：{ports}",
        entry={"handovers": created},
    )


@router.get("/voyage/{voyage_id}/calendar")
def voyage_calendar(voyage_id: int) -> dict:
    """值班员从航次的后续挂靠日历查看每站预约进度。"""
    ok, message = voyage_exists(voyage_id)
    if not ok:
        return {"ok": False, "message": message, "stations": []}
    service: HandoverService = service_for("handover")  # type: ignore[assignment]
    return {"ok": True, **service.calendar(voyage_id)}


@router.post("/berth/tidal-window")
def probe_tidal_window(payload: TidalWindowPayload) -> dict:
    """试算潮窗是否会与其它船冲突；未指定编号时返回一个可受理潮窗。"""
    berth_service = service_for("berth")
    requested = (payload.window_code or "").strip()
    if requested:
        available = tidal_window_available(payload.port, requested)
        return {
            "ok": True,
            "港口名称": payload.port,
            "潮窗编号": requested,
            "可受理": available,
            "message": "潮窗可用，不会与其它船冲突" if available else "该潮窗已被其它船占用",
        }
    allocated = berth_service._allocate_window(payload.port)  # noqa: SLF001
    return {
        "ok": True,
        "港口名称": payload.port,
        "潮窗编号": allocated,
        "可受理": True,
        "message": f"已开放可受理潮窗：{allocated}",
    }

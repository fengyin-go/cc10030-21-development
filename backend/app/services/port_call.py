"""港口挂靠领域服务：跨模块业务链路（航次→挂靠、挂靠→通关）校验。

挂靠记录支持代理在到港日历多选后续港次一次批量交接：创建环节允许先登记
未来挂靠，港次先后顺序改在「确认挂靠/申报离港」以及泊位实靠确认时强制。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import (
    require_entity,
    voyage_exists,
    voyage_port_calls,
)
from app.store import store


class PortCallService(BaseModuleService):
    MODULE = "port_call"
    ENTITY = "挂靠记录"
    OPERATION_TERM = "确认挂靠"
    LIST_FIELDS = ["航次编号", "挂靠港口", "预计到港", "实际到港", "离港时间", "停留原因", "代理人员", "备注说明"]
    REQUIRED_FIELDS = ["航次编号", "挂靠港口", "预计到港"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已离港"]
    ACTION_RULES = {"确认挂靠": "已确认", "延长停留": "待确认", "申报离港": "已离港"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        # 跨模块校验必须在创建条目之前执行，避免自身条目影响顺序判断

        # 跨模块校验：航次必须存在
        voyage_id = values.get("航次编号", "")
        if voyage_id:
            ok, msg = voyage_exists(voyage_id)
            if not ok:
                return None, f"挂靠登记失败：{msg}"

        # 同一航次同一港口不重复登记（批量交接的港次唯一性由交接表再把一道关）
        port = str(values.get("挂靠港口", "")).strip()
        if voyage_id and port:
            for row in voyage_port_calls(voyage_id):
                if str(row.get("挂靠港口", "")) == port:
                    return None, f"挂靠登记失败：航次 {voyage_id} 在{port}的挂靠已存在"

        # 基础必填校验和创建。此处不再要求前一挂靠已离港：
        # 未来港次允许随批量交接一次登记，实际靠泊顺序由动作环节保证。
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing
        return entry, []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "确认挂靠":
            ok, msg = self._predecessor_departed(entry)
            if not ok:
                return None, f"确认挂靠失败：{msg}"
            result, message = super().run_action(entry_id, action)
            if result is not None and not result.get("实际到港"):
                result["实际到港"] = result.get("预计到港", "")
            return result, message

        if action == "申报离港":
            if entry.get("status") != "已确认":
                return None, f"申报离港失败：当前状态为「{entry.get('status')}」，需先确认挂靠"
            result, message = super().run_action(entry_id, action)
            if result is not None and not result.get("离港时间"):
                from datetime import date

                result["离港时间"] = date.today().isoformat()
            return result, message

        return super().run_action(entry_id, action)

    def _predecessor_departed(self, entry: dict[str, Any]) -> tuple[bool, str]:
        """实际到港顺序：同一航次上排在前面的挂靠必须已离港。"""
        voyage_id = entry.get("航次编号", "")
        calls = voyage_port_calls(voyage_id)
        current_seq = next(
            (index for index, row in enumerate(calls) if int(row.get("id", 0)) == int(entry.get("id", 0))),
            0,
        )
        for earlier in calls[:current_seq]:
            if earlier.get("status") != "已离港":
                return False, f"前序挂靠（{earlier.get('挂靠港口', '')}）尚未离港，不能确认本港到港"
        return True, ""

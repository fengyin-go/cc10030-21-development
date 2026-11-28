"""泊位安排领域服务。

泊位办理单只能从关联的未来港次交接表取可受理港次生成：
- 校验交接凭据有效、办理港口与交接港口一致（一个港的预约不能被另一个港抢占）；
- 申请潮窗时分配不会与其它船冲突的潮窗；
- 确认泊位（实靠）必须满足原有已办港次的先后顺序；
- 从同一日历交接重新办理时仍只占用原预约，不重复生成办理单；
- 未实靠预约可随交接释放，归还潮窗给下一艘船。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import (
    handover_predecessors_berthed,
    require_entity,
    tidal_window_available,
)
from app.store import store


class BerthService(BaseModuleService):
    MODULE = "berth"
    ENTITY = "泊位安排"
    OPERATION_TERM = "确认泊位"
    LIST_FIELDS = [
        "港口名称", "泊位编号", "靠泊船舶", "计划靠泊", "计划离泊",
        "实际靠泊", "实际离泊", "关联交接", "潮窗编号", "凭据编号", "备注说明",
    ]
    REQUIRED_FIELDS = ["港口名称", "泊位编号", "靠泊船舶"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已完成", "已释放"]
    ACTION_RULES = {"确认泊位": "已确认", "调整时间": "待确认", "标记完成": "已完成"}
    NEGATIVE_ACTIONS = []

    # ------------------------------------------------------------------ 登记
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        handover_id = values.get("关联交接")
        handover = require_entity("handover", handover_id) if handover_id else None
        if handover_id and handover is None:
            return None, "泊位登记失败：关联的未来港次交接记录不存在"

        if handover is not None:
            # 凭据必须有效：释放后原凭据立即作废
            if handover.get("凭据状态") == "已作废":
                return None, "泊位登记失败：交接凭据已作废，不能凭原凭据办理靠泊"
            if handover.get("status") == "已释放":
                return None, "泊位登记失败：该港次预约已释放，潮窗已归还"

            port = str(values.get("港口名称", "")).strip()
            if port and port != str(handover.get("挂靠港口", "")):
                return None, (
                    f"泊位登记失败：本办理单属于{handover.get('挂靠港口', '')}港次，"
                    f"不能被{port}的办理单抢占"
                )

            # 同一交接从日历重复办理时仍只占用原预约
            existing = self._find_by_handover(int(handover["id"]))
            if existing is not None:
                return existing, "该港次已存在泊位办理单，继续沿用原预约"

        # 潮窗必须在落库前分配：否则新建条目会带着候选潮窗被算作占用，
        # 导致同一潮窗误判为冲突。
        target_port = str(values.get("港口名称", "")).strip()
        if handover is not None:
            target_port = str(handover.get("挂靠港口", target_port))
        window_code = self._allocate_window(target_port, values.get("潮窗编号"))

        # 基础必填校验和创建
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing

        if handover is not None:
            entry["港口名称"] = handover.get("挂靠港口", entry["港口名称"])
            entry["计划靠泊"] = entry.get("计划靠泊") or handover.get("预计到港", "")
            entry["凭据编号"] = handover.get("凭据编号", "")
            entry["潮窗编号"] = window_code
            handover["关联泊位"] = int(entry["id"])
            # 交接表同步进入留窗态，东港代理可查「已留窗 / 待西港条件齐备」
            if handover.get("status") in ("草稿", "待受理"):
                handover["status"] = "已留窗"
                handover["预约状态"] = "已留窗"
        else:
            entry["潮窗编号"] = window_code

        return entry, []

    # ------------------------------------------------------------------ 动作
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "确认泊位":
            return self._confirm(entry)
        if action == "标记完成":
            return self._complete(entry)

        # 调整时间：已释放的办理单不能再调整
        if entry.get("status") == "已释放":
            return None, "调整失败：该泊位预约已释放"
        result, msg = super().run_action(entry_id, action)
        return result, msg

    def _confirm(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") == "已释放":
            return None, "确认泊位失败：该预约已释放，潮窗已归还"
        if entry.get("status") == "已确认":
            return entry, "泊位已确认，无需重复操作"

        handover = require_entity("handover", entry.get("关联交接")) if entry.get("关联交接") else None
        if handover is not None:
            if handover.get("凭据状态") == "已作废":
                return None, "确认泊位失败：交接凭据已作废"
            # 实际靠泊仍要满足原有已办港次先后
            ok, msg = handover_predecessors_berthed(handover)
            if not ok:
                return None, f"确认泊位失败：{msg}"

        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        if not entry.get("实际靠泊"):
            entry["实际靠泊"] = entry.get("计划靠泊", "")

        if handover is not None and handover.get("status") != "已实靠":
            handover["status"] = "已实靠"
            handover["预约状态"] = "已实靠"
            handover["pending"] = False
        return entry, f"{entry.get('港口名称', '')}泊位已确认，船舶实靠"

    def _complete(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") == "已释放":
            return None, "标记完成失败：该预约已释放"
        result, msg = super().run_action(entry["id"], "标记完成")
        if result is None:
            return None, msg
        handover = require_entity("handover", entry.get("关联交接")) if entry.get("关联交接") else None
        if handover is not None:
            handover["status"] = "已实靠"
            handover["预约状态"] = "已实靠"
            handover["pending"] = False
        return result, msg

    # ------------------------------------------------------------------ 辅助
    def _find_by_handover(self, handover_id: int) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if int(row.get("关联交接", 0) or 0) == handover_id and row.get("status") != "已释放":
                return row
        return None

    def _allocate_window(self, port: str, preferred: Any = None) -> str:
        """分配一个在本港口不与其它船冲突的潮窗。"""
        candidate = str(preferred or "").strip()
        if candidate and tidal_window_available(port, candidate):
            return candidate

        used = {
            str(row.get("潮窗编号", ""))
            for row in store.rows(self.MODULE)
            if str(row.get("港口名称", "")) == str(port) and row.get("status") != "已释放"
        }
        index = 1
        while True:
            candidate = f"{port}-潮窗{index:02d}"
            if candidate not in used:
                return candidate
            index += 1

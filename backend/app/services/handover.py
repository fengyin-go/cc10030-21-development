"""未来港次交接表领域服务。

港口代理在到港日历上多选后续挂靠后批量交接，泊位安排模块从交接表取可受理
港次，校验后确认为实际预约。交接表承载预约全生命周期：

待受理 → 已留窗（已落泊位/潮窗）→ 已实靠
                 └→ 已释放（航次取消、尚未实靠的预约归还潮窗）

凭据一次性有效：预约释放后凭据作废，拿原凭据重新办理靠泊会被拒绝。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import (
    find_port_call,
    handover_predecessors_berthed,
    require_entity,
    voyage_exists,
    voyage_handovers,
    voyage_port_calls,
)
from app.store import store


class HandoverService(BaseModuleService):
    MODULE = "handover"
    ENTITY = "未来港次交接"
    OPERATION_TERM = "受理交接"
    LIST_FIELDS = [
        "航次编号", "港次序号", "挂靠港口", "预计到港", "代理人员",
        "关联挂靠", "预约状态", "凭据编号", "凭据状态", "备注说明",
    ]
    REQUIRED_FIELDS = ["航次编号", "挂靠港口", "预计到港"]
    # 已释放是终态之外的归还态，放在状态顺序最后仅用于统计，不参与正常流转。
    STATUS_ORDER = ["草稿", "待受理", "已留窗", "已实靠", "已释放"]
    ACTION_RULES = {
        "受理交接": "已留窗",
        "确认实靠": "已实靠",
        "释放预约": "已释放",
    }
    NEGATIVE_ACTIONS = ["释放预约"]

    # ------------------------------------------------------------------ 登记
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        voyage_id = values.get("航次编号", "")
        port = str(values.get("挂靠港口", "")).strip()

        if voyage_id:
            ok, msg = voyage_exists(voyage_id)
            if not ok:
                return None, f"交接登记失败：{msg}"

        # 交接必须对应航次下真实存在的挂靠记录
        port_call = find_port_call(voyage_id, port) if voyage_id and port else None
        if voyage_id and port and port_call is None:
            return None, f"交接登记失败：航次 {voyage_id} 下不存在港口「{port}」的挂靠记录"

        # 同一港次的预约不能被另一份办理单抢占
        if port_call is not None and self._find_by_port_call(int(port_call["id"])) is not None:
            return None, f"交接登记失败：{port} 港次已存在交接办理单，不能重复抢占"

        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing

        # 交接单登记即进入待受理队列，等待泊位安排模块取单
        entry["status"] = "待受理"
        entry["pending"] = True
        if port_call is not None:
            entry["关联挂靠"] = int(port_call["id"])
            entry["港次序号"] = self._next_sequence(voyage_id, port_call)
        entry["预约状态"] = entry["status"]
        if not entry.get("凭据编号"):
            entry["凭据编号"] = f"HD-{int(entry['id']):04d}"
        entry["凭据状态"] = "有效"
        return entry, []

    def batch_handovers(
        self,
        voyage_id: str | int,
        ports: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]] | None, str]:
        """代理在到港日历多选一组后续挂靠，一次提交批量交接。

        入参 ports: [{"挂靠港口": "西港", "预计到港": "2026-12-11", "代理人员": "..."}]
        原子语义：任一港次校验失败则整批不写入。
        """
        ok, msg = voyage_exists(voyage_id)
        if not ok:
            return None, f"批量交接失败：{msg}"
        if not ports:
            return None, "批量交接失败：未选择任何挂靠港次"

        existing = {str(row.get("挂靠港口", "")) for row in voyage_handovers(voyage_id)}
        port_call_svc_rows = store.rows("port_call")
        existing_calls = {str(row.get("挂靠港口", "")) for row in voyage_port_calls(voyage_id)}

        chosen: list[str] = []
        for item in ports:
            port = str(item.get("挂靠港口", "")).strip()
            if not port:
                return None, "批量交接失败：存在未填写挂靠港口的港次"
            if port in chosen:
                return None, f"批量交接失败：{port} 在本次提交中重复选择"
            if port in existing:
                return None, f"批量交接失败：{port} 港次已存在交接办理单"
            chosen.append(port)

        created_calls: list[dict[str, Any]] = []
        created_handovers: list[dict[str, Any]] = []
        try:
            for item in ports:
                port = str(item.get("挂靠港口", "")).strip()
                if port in existing_calls:
                    port_call = find_port_call(voyage_id, port)
                else:
                    call_values = {
                        "航次编号": voyage_id,
                        "挂靠港口": port,
                        "预计到港": item.get("预计到港", ""),
                        "代理人员": item.get("代理人员", ""),
                        "备注说明": item.get("备注说明", "批量交接登记"),
                    }
                    port_call = self._append_port_call(call_values)
                    if port_call is None:
                        raise ValueError(f"{port} 挂靠登记缺少必填字段")
                    created_calls.append(port_call)
                    existing_calls.add(port)

                handover, problem = self.create_entry({
                    "航次编号": voyage_id,
                    "挂靠港口": port,
                    "预计到港": port_call.get("预计到港") or item.get("预计到港", ""),
                    "代理人员": item.get("代理人员", port_call.get("代理人员", "")),
                    "备注说明": item.get("备注说明", "到港日历批量交接"),
                })
                if handover is None:
                    raise ValueError(str(problem))
                created_handovers.append(handover)
        except ValueError as exc:
            # 回滚整批写入
            for handover in created_handovers:
                store.rows(self.MODULE).remove(handover)
            for call in created_calls:
                port_call_svc_rows.remove(call)
            return None, f"批量交接失败：{exc}"

        return created_handovers, ""

    # ------------------------------------------------------------------ 动作
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "受理交接":
            return self._accept(entry)
        if action == "确认实靠":
            return self._confirm_berth(entry)
        if action == "释放预约":
            return self._release(entry)
        return None, f"动作「{action}」暂未实现"

    def _accept(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") in ("已留窗", "已实靠"):
            return entry, f"{entry.get('挂靠港口', '')}预约已留窗，无需重复受理"
        if entry.get("status") == "已释放":
            return None, "交接办理失败：该预约已释放，原凭据已作废，不能重新受理"
        if entry.get("凭据状态") == "已作废":
            return None, "交接办理失败：凭据已作废，请重新发起交接获取新凭据"

        entry["status"] = "已留窗"
        entry["预约状态"] = "已留窗"
        entry["pending"] = True
        return entry, f"{entry.get('挂靠港口', '')}港次已受理，潮窗预约已留窗"

    def _confirm_berth(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") == "已实靠":
            return entry, f"{entry.get('挂靠港口', '')}已实靠，无需重复确认"
        if entry.get("status") == "已释放":
            return None, "实靠确认失败：预约已释放，潮窗已归还"
        if entry.get("凭据状态") == "已作废":
            return None, "实靠确认失败：凭据已作废，不能办理靠泊"
        if entry.get("status") != "已留窗":
            return None, f"实靠确认失败：当前状态为「{entry.get('status')}」，需先受理留窗"

        # 实际靠泊仍要满足原有已办港次的先后顺序
        ok, msg = handover_predecessors_berthed(entry)
        if not ok:
            return None, f"实靠确认失败：{msg}"

        berth = self._linked_berth(entry)
        if berth is None:
            return None, "实靠确认失败：泊位安排尚未根据本交接表生成预约"

        entry["status"] = "已实靠"
        entry["预约状态"] = "已实靠"
        entry["pending"] = False
        return entry, f"{entry.get('挂靠港口', '')}已确认实靠，占用泊位 {berth.get('泊位编号', '')}"

    def _release(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") == "已实靠":
            return None, "释放失败：该港次已实际靠泊，不能释放预约"
        if entry.get("status") == "已释放":
            return entry, "预约已释放，潮窗已可由下一艘船使用"

        entry["status"] = "已释放"
        entry["预约状态"] = "已释放"
        entry["pending"] = False
        entry["abnormal"] = True
        # 凭据随释放一次性作废
        entry["凭据状态"] = "已作废"

        berth = self._linked_berth(entry)
        if berth is not None and berth.get("status") != "已完成":
            berth["status"] = "已释放"
            berth["pending"] = False
            berth["abnormal"] = True
            berth["实际靠泊"] = ""
        return entry, f"{entry.get('挂靠港口', '')}未实靠预约已释放，潮窗已归还"

    # ------------------------------------------------------------------ 查询
    def calendar(self, voyage_id: str | int) -> dict[str, Any]:
        """航次后续挂靠日历：每站挂靠 + 交接预约进度 + 泊位留窗情况。"""
        voyage = require_entity("voyage", voyage_id)
        handovers = voyage_handovers(voyage_id)
        handover_by_call = {
            str(row.get("关联挂靠", "")): row for row in handovers
        }
        stations: list[dict[str, Any]] = []
        for index, call in enumerate(voyage_port_calls(voyage_id), start=1):
            handover = handover_by_call.get(str(call.get("id", "")))
            berth = self._linked_berth(handover) if handover else None
            stations.append({
                "港次序号": index,
                "挂靠记录id": call.get("id"),
                "挂靠港口": call.get("挂靠港口", ""),
                "预计到港": call.get("预计到港", ""),
                "挂靠状态": call.get("status", ""),
                "交接id": handover.get("id") if handover else None,
                "预约状态": handover.get("预约状态") if handover else "未交接",
                "凭据编号": handover.get("凭据编号") if handover else "",
                "凭据状态": handover.get("凭据状态") if handover else "",
                "泊位编号": berth.get("泊位编号") if berth else "",
                "潮窗编号": berth.get("潮窗编号") if berth else "",
                "泊位状态": berth.get("status") if berth else "",
            })
        return {
            "航次编号": int(voyage_id) if str(voyage_id).isdigit() else voyage_id,
            "航次状态": voyage.get("status") if voyage else "",
            "stations": stations,
        }

    # ------------------------------------------------------------------ 辅助
    def _find_by_port_call(self, port_call_id: int) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if int(row.get("关联挂靠", 0) or 0) == port_call_id:
                return row
        return None

    def _next_sequence(self, voyage_id: str | int, port_call: dict[str, Any]) -> int:
        calls = voyage_port_calls(voyage_id)
        for index, call in enumerate(calls, start=1):
            if int(call.get("id", 0)) == int(port_call.get("id", 0)):
                return index
        return len(calls)

    def _append_port_call(self, values: dict[str, Any]) -> dict[str, Any] | None:
        """批量交接内联登记挂靠记录（跳过顺序拦截，顺序在实靠环节保证）。"""
        rows = store.rows("port_call")
        required = ["航次编号", "挂靠港口", "预计到港"]
        if any(not str(values.get(field) or "").strip() for field in required):
            return None
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        fields = [
            "航次编号", "挂靠港口", "预计到港", "实际到港", "离港时间",
            "停留原因", "代理人员", "备注说明",
        ]
        entry.update({field: values.get(field, "") for field in fields})
        entry["status"] = "待确认"
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry

    def _linked_berth(self, handover_row: dict[str, Any] | None) -> dict[str, Any] | None:
        if not handover_row:
            return None
        link_id = handover_row.get("关联泊位")
        if link_id:
            return store.find("berth", int(link_id))
        for berth in store.rows("berth"):
            if int(berth.get("关联交接", 0) or 0) == int(handover_row.get("id", 0)):
                handover_row["关联泊位"] = int(berth["id"])
                return berth
        return None

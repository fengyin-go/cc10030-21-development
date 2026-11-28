"""未来港次交接 / 泊位预约全链路测试。

覆盖业务叙述：
- 代理多选后续挂靠批量交接（一次提交一组港次）；
- 泊位安排从交接表取可受理港次，校验后确认为实际预约；
- 一个港的预约不能被另一个港的办理单抢占；
- 潮窗不与其它船冲突；东港代理可查已留窗/待西港条件齐备；
- 实际靠泊遵循港次先后；重复办理沿用原预约；
- 航次取消后释放未实靠预约，原凭据再办被拒；已实靠港次照旧可查。
"""
from __future__ import annotations

import pytest

from app.services.berth import BerthService
from app.services.handover import HandoverService
from app.services.port_call import PortCallService
from app.services.vessel import VesselService
from app.services.voyage import VoyageService
from app.store import store


@pytest.fixture()
def voyage_id() -> int:
    """搭建一艘新船 + 新航次，返回航次 id（数据与其他测试隔离）。"""
    vessel_svc = VesselService()
    vessel, _ = vessel_svc.create_entry({
        "船名": "交接测试船", "总吨位": "30000", "载重吨": "50000",
    })
    assert vessel is not None
    vessel_svc.run_action(vessel["id"], "确认档案")

    voyage_svc = VoyageService()
    voyage, problem = voyage_svc.create_entry({
        "船舶编号": vessel["id"], "航线编号": 3, "计划离港": "2026-12-01",
    })
    assert voyage is not None, problem
    return int(voyage["id"])


@pytest.fixture()
def scenario(voyage_id: int) -> dict:
    """完成北港已离港、西港/东港批量交接并留窗的标准场景。"""
    port_svc = PortCallService()
    handover_svc = HandoverService()
    berth_svc = BerthService()

    # 首站北港：登记 → 确认 → 离港（离港回执后补）
    first, problem = port_svc.create_entry({
        "航次编号": voyage_id, "挂靠港口": "北港", "预计到港": "2026-12-01",
    })
    assert first is not None, problem
    port_svc.run_action(first["id"], "确认挂靠")
    port_svc.run_action(first["id"], "申报离港")

    # 在西港、东港到港日历多选两站，一次批量交接
    handovers, problem = handover_svc.batch_handovers(voyage_id, [
        {"挂靠港口": "西港", "预计到港": "2026-12-08", "代理人员": "西港代理"},
        {"挂靠港口": "东港", "预计到港": "2026-12-14", "代理人员": "东港代理"},
    ])
    assert handovers is not None, problem
    west, east = handovers[0], handovers[1]

    # 先为末站东港申请潮窗预约，再办西港
    east_berth, problem = berth_svc.create_entry({
        "港口名称": "东港", "泊位编号": "B-东05", "靠泊船舶": "交接测试船",
        "关联交接": east["id"],
    })
    assert east_berth is not None, problem
    west_berth, problem = berth_svc.create_entry({
        "港口名称": "西港", "泊位编号": "B-西08", "靠泊船舶": "交接测试船",
        "关联交接": west["id"],
    })
    assert west_berth is not None, problem

    return {
        "voyage_id": voyage_id,
        "port_calls": {row["挂靠港口"]: row for row in store.rows("port_call")
                       if str(row.get("航次编号")) == str(voyage_id)},
        "handovers": {row["挂靠港口"]: row for row in handovers},
        "berths": {"西港": west_berth, "东港": east_berth},
    }


class TestBatchHandover:
    def test_batch_creates_future_calls_and_handovers(self, voyage_id):
        svc = HandoverService()
        created, problem = svc.batch_handovers(voyage_id, [
            {"挂靠港口": "西港", "预计到港": "2026-12-08"},
            {"挂靠港口": "东港", "预计到港": "2026-12-14"},
        ])
        assert created is not None, problem
        assert len(created) == 2
        ports = [row["挂靠港口"] for row in created]
        assert ports == ["西港", "东港"]
        # 挂靠记录同步登记，港次序号按航次挂靠顺序生成
        assert [row["港次序号"] for row in created] == [1, 2]
        # 一次性凭据已签发
        assert all(row["凭据编号"].startswith("HD-") for row in created)
        assert all(row["凭据状态"] == "有效" for row in created)

    def test_batch_is_atomic_on_duplicate_port(self, voyage_id, scenario):
        svc = HandoverService()
        before = len(store.rows("handover"))
        created, problem = svc.batch_handovers(voyage_id, [
            {"挂靠港口": "南港", "预计到港": "2026-12-20"},
            {"挂靠港口": "东港", "预计到港": "2026-12-14"},  # 已存在交接
        ])
        assert created is None
        assert "东港" in problem
        # 整批回滚：不新增交接，也不残留南港挂靠
        assert len(store.rows("handover")) == before
        assert not any(
            str(row.get("航次编号")) == str(voyage_id) and row.get("挂靠港口") == "南港"
            for row in store.rows("port_call")
        )

    def test_batch_rejects_unknown_voyage(self):
        created, problem = HandoverService().batch_handovers(99999, [
            {"挂靠港口": "西港", "预计到港": "2026-12-08"},
        ])
        assert created is None
        assert "不存在" in problem

    def test_single_port_call_create_no_longer_blocks_future_calls(self, voyage_id):
        """批量交接放开创建顺序：北港未离港时也能先登记西港未来挂靠。"""
        svc = PortCallService()
        first, _ = svc.create_entry({
            "航次编号": voyage_id, "挂靠港口": "北港", "预计到港": "2026-12-01",
        })
        assert first is not None
        second, problem = svc.create_entry({
            "航次编号": voyage_id, "挂靠港口": "西港", "预计到港": "2026-12-08",
        })
        assert second is not None, problem


class TestBerthReservation:
    def test_berth_takes_acceptable_handover_and_holds_window(self, scenario):
        east = scenario["handovers"]["东港"]
        east_berth = scenario["berths"]["东港"]
        assert east_berth["凭据编号"] == east["凭据编号"]
        assert east_berth["潮窗编号"]  # 已分配不冲突潮窗
        # 交接表同步进入留窗态，东港代理可查
        assert east["status"] == "已留窗"
        assert east["关联泊位"] == east_berth["id"]

    def test_other_port_cannot_preempt_reservation(self, scenario):
        east = scenario["handovers"]["东港"]
        berth_svc = BerthService()
        entry, problem = berth_svc.create_entry({
            "港口名称": "西港",  # 拿东港的交接单去西港办
            "泊位编号": "B-西99", "靠泊船舶": "交接测试船",
            "关联交接": east["id"],
        })
        assert entry is None
        assert "不能被" in problem and "抢占" in problem

    def test_tidal_window_conflict_allocates_another(self, scenario):
        occupied = scenario["berths"]["东港"]["潮窗编号"]
        berth_svc = BerthService()
        # 另一艘船显式申请已占用潮窗：自动避开，分配同港其它潮窗
        other, problem = berth_svc.create_entry({
            "港口名称": "东港", "泊位编号": "B-东06", "靠泊船舶": "另一艘船",
            "潮窗编号": occupied,
        })
        assert other is not None, problem
        assert other["潮窗编号"] != occupied

    def test_reapply_same_handover_keeps_original_reservation(self, scenario):
        east = scenario["handovers"]["东港"]
        original = scenario["berths"]["东港"]
        berth_svc = BerthService()
        again, message = berth_svc.create_entry({
            "港口名称": "东港", "泊位编号": "B-东99", "靠泊船舶": "交接测试船",
            "关联交接": east["id"],
        })
        # 不新建办理单，仍占用原预约、原潮窗
        assert again["id"] == original["id"]
        assert again["潮窗编号"] == original["潮窗编号"]
        assert "沿用原预约" in message


class TestBerthingOrder:
    def test_east_cannot_berth_before_west(self, scenario):
        east_berth = scenario["berths"]["东港"]
        berth_svc = BerthService()
        entry, problem = berth_svc.run_action(east_berth["id"], "确认泊位")
        assert entry is None
        assert "前序港次" in problem and "西港" in problem

    def test_west_then_east_berth_in_sequence(self, scenario):
        berth_svc = BerthService()
        handover_svc = HandoverService()
        west_berth = scenario["berths"]["西港"]
        east_berth = scenario["berths"]["东港"]

        confirmed, message = berth_svc.run_action(west_berth["id"], "确认泊位")
        assert confirmed is not None, message
        assert confirmed["status"] == "已确认"
        # 交接表同步实靠
        west = scenario["handovers"]["西港"]
        assert handover_svc.get_entry(west["id"])["status"] == "已实靠"

        # 西港实靠后东港才能确认
        east_confirmed, message = berth_svc.run_action(east_berth["id"], "确认泊位")
        assert east_confirmed is not None, message
        assert east_confirmed["status"] == "已确认"
        assert scenario["handovers"]["东港"]["status"] == "已实靠"

    def test_port_call_confirm_enforces_departure_order(self, voyage_id):
        svc = PortCallService()
        first, _ = svc.create_entry({
            "航次编号": voyage_id, "挂靠港口": "北港", "预计到港": "2026-12-01",
        })
        second, _ = svc.create_entry({
            "航次编号": voyage_id, "挂靠港口": "西港", "预计到港": "2026-12-08",
        })
        # 北港未离港，西港不能确认到港
        entry, problem = svc.run_action(second["id"], "确认挂靠")
        assert entry is None
        assert "北港" in problem
        # 北港补离港后顺序放行
        svc.run_action(first["id"], "确认挂靠")
        svc.run_action(first["id"], "申报离港")
        ok, message = svc.run_action(second["id"], "确认挂靠")
        assert ok is not None, message


class TestReleaseAndCredential:
    def test_release_unberthed_reservation_frees_window(self, scenario):
        east = scenario["handovers"]["东港"]
        east_berth = scenario["berths"]["东港"]
        freed_window = east_berth["潮窗编号"]
        svc = HandoverService()

        released, message = svc.run_action(east["id"], "释放预约")
        assert released is not None, message
        assert released["预约状态"] == "已释放"
        assert released["凭据状态"] == "已作废"
        # 泊位办理单同步释放，潮窗可给下一艘船
        assert store.find("berth", east_berth["id"])["status"] == "已释放"

        berth_svc = BerthService()
        # 释放后该潮窗不再被视为占用
        from app.services.cross_module import tidal_window_available
        assert tidal_window_available("东港", freed_window)
        next_ship, problem = berth_svc.create_entry({
            "港口名称": "东港", "泊位编号": "B-东07", "靠泊船舶": "下一艘船",
            "潮窗编号": freed_window,
        })
        assert next_ship is not None, problem
        # 显式申请已归还潮窗时可直接复用
        assert next_ship["潮窗编号"] == freed_window

    def test_reapply_with_void_credential_is_rejected(self, scenario):
        east = scenario["handovers"]["东港"]
        svc = HandoverService()
        released, _ = svc.run_action(east["id"], "释放预约")
        assert released is not None

        berth_svc = BerthService()
        entry, problem = berth_svc.create_entry({
            "港口名称": "东港", "泊位编号": "B-东08", "靠泊船舶": "交接测试船",
            "关联交接": east["id"],
        })
        assert entry is None
        assert "凭据已作废" in problem

        # 交接动作层面同样拒绝重新受理/实靠
        again, problem = svc.run_action(east["id"], "受理交接")
        assert again is None and "凭据已作废" in problem
        again, problem = svc.run_action(east["id"], "确认实靠")
        assert again is None

    def test_cannot_release_already_berthed_call(self, scenario):
        berth_svc = BerthService()
        handover_svc = HandoverService()
        berth_svc.run_action(scenario["berths"]["西港"]["id"], "确认泊位")
        west = scenario["handovers"]["西港"]
        entry, problem = handover_svc.run_action(west["id"], "释放预约")
        assert entry is None
        assert "已实际靠泊" in problem

    def test_previous_berthed_calls_remain_queryable_after_release(self, scenario):
        handover_svc = HandoverService()
        berth_svc = BerthService()
        # 西港实靠，东港随后取消释放
        berth_svc.run_action(scenario["berths"]["西港"]["id"], "确认泊位")
        handover_svc.run_action(scenario["handovers"]["东港"]["id"], "释放预约")

        west = handover_svc.get_entry(scenario["handovers"]["西港"]["id"])
        assert west["预约状态"] == "已实靠"
        west_berth = store.find("berth", scenario["berths"]["西港"]["id"])
        assert west_berth["status"] == "已确认"

        # 日历照旧可查各站进度
        calendar = handover_svc.calendar(scenario["voyage_id"])
        by_port = {station["挂靠港口"]: station for station in calendar["stations"]}
        assert by_port["西港"]["预约状态"] == "已实靠"
        assert by_port["东港"]["预约状态"] == "已释放"
        assert by_port["北港"]["挂靠状态"] == "已离港"


class TestCalendarProgress:
    def test_calendar_reports_each_station_progress(self, scenario):
        svc = HandoverService()
        calendar = svc.calendar(scenario["voyage_id"])
        assert [station["挂靠港口"] for station in calendar["stations"]] == ["北港", "西港", "东港"]
        east = next(s for s in calendar["stations"] if s["挂靠港口"] == "东港")
        # 东港代理可查：潮窗已留，但西港未实靠
        assert east["预约状态"] == "已留窗"
        assert east["潮窗编号"]
        west = next(s for s in calendar["stations"] if s["挂靠港口"] == "西港")
        assert west["预约状态"] == "已留窗"

"""原位测试领域服务：开测时要核对当前有效的设备预约与标定状态。

现场开测流程：
1. 测试记录上可以预约设备（``预约设备``），并可登记预计占用时段，
   供返标排期回查“这台设备什么时候被占用”。
2. 开始测试时必须给出实际设备号，或让系统在预约设备仍可用时沿用它。
   设备要同时满足：本工地已登记、标定有效、不在返标交接单里、已被本测试预约
   （或显式作为替代设备确认）、没有被别的测试受领。
3. 开测瞬间把当时有效的设备状态快照写回记录（设备状态快照/受领人/受领时间），
   后续改约用“改约换机”重新核对，旧设备号保留在“原设备号”里，
   这样已开始的实测和后来改约可以分别核对实际设备号。
4. 没有分配到合格替代时，不写入实际设备号，也不能把已返标设备记成在场使用。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services import equipment_registry as registry
from app.services.base import BaseModuleService
from app.store import store


class InSituTestService(BaseModuleService):
    MODULE = registry.TEST_MODULE
    ENTITY = "测试记录"
    OPERATION_TERM = "开始测试"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "测试编号", "测试钻孔", "测试类型", "测试深度", "测试结果", "操作人", "测试日期",
        "预约设备", "实际设备号", "预计占用开始", "预计占用结束", "受领人", "备注说明",
    ]
    REQUIRED_FIELDS = ["测试编号", "测试钻孔", "测试类型"]
    STATUS_ORDER = ["待测试", "已测试", "已记录", "异常数据"]
    ACTION_RULES = {"开始测试": "已测试", "记录数据": "已记录", "改约换机": "待测试", "标记异常": "异常数据"}
    NEGATIVE_ACTIONS = []

    def transaction_modules(self) -> list[str]:
        return [registry.EQUIPMENT_MODULE, registry.HANDOVER_MODULE]

    def availability(self, no: str) -> dict[str, Any]:
        """设备当前状态、预计占用时段和候补设备，供开测前回查。"""
        return registry.availability(no)

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "开始测试":
            return self._start(entry, values)
        if action == "改约换机":
            return self._rebook(entry, values)
        if action == "记录数据" and not str(entry.get("实际设备号") or "").strip():
            return None, "测试尚未受领实际设备号，不能记录数据"
        return super()._run_action(entry_id, action, values)

    def _start(
        self, entry: dict[str, Any], values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != "待测试":
            return None, f"测试当前为「{entry.get('status')}」，只有待测试的记录可以开始测试"
        booked = str(values.get("预约设备") or entry.get("预约设备") or "").strip()
        requested = str(
            values.get("实际设备号") or values.get("替代设备") or booked
        ).strip()
        if not requested:
            return None, "开始测试需要预约设备或实际设备号，无法确认现场使用的是哪台仪器"
        used = registry.find_equipment(requested)
        site = registry.normalize_site(values.get("所属工地") or entry.get("所属工地"))
        if used is not None and registry.row_site(used) != site:
            return None, f"设备 {requested} 不在本工地设备台账登记，不能在现场使用"
        blockers = registry.device_blockers(
            used, site=site, exclude_test_id=entry.get("id"))
        if blockers:
            offered = registry.substitute_numbers(
                site, exclude=[requested],
                start=registry.parse_datetime(entry.get("预计占用开始")),
                end=registry.parse_datetime(entry.get("预计占用结束"), end_of_day=True),
            )
            if not offered:
                offered = registry.substitute_numbers(site, exclude=[requested])
            message = f"设备 {requested} 不能用于开始测试：{'；'.join(blockers)}"
            if offered:
                message += f"。可用替代设备：{'、'.join(offered)}，请改约后再开测"
            else:
                message += "。当前没有合格替代设备，不能把该设备记成正在场使用"
            return None, message
        if booked and requested != booked and not (values.get("替代设备") or "").strip():
            return None, (
                f"实际设备 {requested} 与预约设备 {booked} 不一致；"
                "换用其他设备需明确指定替代设备"
            )
        if booked and requested == booked:
            booked_at = registry.parse_datetime(entry.get("预计占用开始"))
            for other in registry.occupying_tests(requested, exclude_id=entry.get("id")):
                start, end = registry.booking_window(other)
                mine_end = registry.parse_datetime(entry.get("预计占用结束"), end_of_day=True)
                if registry.windows_overlap(booked_at, mine_end, start, end):
                    return None, (
                        f"预约设备 {requested} 在该时段已被测试 "
                        f"{other.get('测试编号')} 占用，请改约其他设备"
                    )

        now = datetime.now()
        snapshot = f"{used.get('status')}（有效期至 {used.get('有效期至')}）"
        entry["预约设备"] = booked or requested
        entry["实际设备号"] = requested
        entry["设备状态快照"] = snapshot
        entry["受领人"] = str(values.get("受领人") or values.get("操作人") or entry.get("操作人") or "").strip()
        entry["受领时间"] = str(values.get("受领时间") or now.replace(microsecond=0).isoformat())
        if values.get("预计占用开始"):
            entry["预计占用开始"] = values.get("预计占用开始")
        if values.get("预计占用结束"):
            entry["预计占用结束"] = values.get("预计占用结束")
        entry["开测说明"] = f"实际使用 {requested}（{snapshot}），受领人 {entry['受领人'] or '未登记'}"
        entry, message = super()._run_action(entry.get("id"), "开始测试", values)
        if entry is not None:
            entry["操作人"] = entry.get("操作人") or values.get("操作人")
        return entry, message

    def _rebook(
        self, entry: dict[str, Any], values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        """改约：重新核对新设备，保留原设备号以便分别核对已发生的实测。"""
        new_no = str(values.get("实际设备号") or values.get("替代设备") or "").strip()
        if not new_no:
            return None, "改约需要指定新的实际设备号"
        site = registry.normalize_site(values.get("所属工地") or entry.get("所属工地"))
        used = registry.find_equipment(new_no)
        blockers = registry.device_blockers(
            used, site=site, exclude_test_id=entry.get("id"))
        if blockers:
            offered = registry.substitute_numbers(site, exclude=[new_no])
            message = f"新设备 {new_no} 不可用：{'；'.join(blockers)}"
            if offered:
                message += f"。可用替代设备：{'、'.join(offered)}"
            return None, message
        if entry.get("status") == "已记录":
            return None, "测试已记录完成，不能再改约设备"
        original = entry.get("实际设备号")
        entry["原设备号"] = original or entry.get("原设备号")
        entry["改约记录"] = entry.get("改约记录") or []
        entry["改约记录"].append({
            "原设备号": original,
            "新设备号": new_no,
            "改约时间": datetime.now().replace(microsecond=0).isoformat(),
        })
        entry["实际设备号"] = new_no
        entry["预约设备"] = str(values.get("预约设备") or new_no).strip()
        entry["设备状态快照"] = f"{used.get('status')}（有效期至 {used.get('有效期至')}）"
        entry["受领人"] = str(values.get("受领人") or entry.get("受领人") or entry.get("操作人") or "").strip()
        entry["受领时间"] = str(values.get("受领时间") or entry.get("受领时间") or datetime.now().replace(microsecond=0).isoformat())
        if values.get("预计占用开始"):
            entry["预计占用开始"] = values.get("预计占用开始")
        if values.get("预计占用结束"):
            entry["预计占用结束"] = values.get("预计占用结束")
        if entry.get("status") != "已测试":
            entry["status"] = "待测试"
            entry["pending"] = True
            entry["abnormal"] = False
        entry["开测说明"] = (
            f"改约至 {new_no}（{entry['设备状态快照']}），原设备 "
            f"{entry.get('原设备号') or '无'}"
        )
        return entry, f"测试已改约至设备 {new_no}"

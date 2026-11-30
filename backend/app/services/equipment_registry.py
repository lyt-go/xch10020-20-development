"""设备台账的共用读模型：标定状态、返标交接、原位测试预约与占用。

这些函数只读 ``store.rows``，调用方负责把它们放进同一个写事务里，
这样“查到的状态”和“即将写入的交接/受领”不会在并发提交之间漂移。
"""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Any, Iterable

from app.store import store

EQUIPMENT_MODULE = "equipment_calib"
HANDOVER_MODULE = "return_handover"
TEST_MODULE = "in_situ_test"

# 仍占用设备的返标交接单状态（已收工/已作废不再占用）。
ACTIVE_HANDOVER_STATUSES = ("待返标", "已交接")
# 已实际开测、尚未记录完成的状态。测试记录完成后设备释放。
ACTIVE_TEST_STATUSES = ("已测试",)
# 可以用于现场测试的标定状态。
USABLE_CALIB_STATUSES = ("已标定",)
# 可以安排返标的标定状态；不合格＝已停用，永远不返标。
RETURNABLE_CALIB_STATUSES = ("待标定", "已标定", "已过期")
DEFAULT_SITE = "本工地"

STRIP_CHARS = " \t\r\n，,、;；/|"


def equipment_no(row: dict[str, Any] | None) -> str:
    return str((row or {}).get("仪器编号") or "").strip()


def normalize_site(value: Any) -> str:
    return str(value or "").strip() or DEFAULT_SITE


def row_site(row: dict[str, Any]) -> str:
    return normalize_site(row.get("所属工地"))


def parse_datetime(value: Any, *, end_of_day: bool = False) -> datetime | None:
    """把 ``2026-12-02`` / ``2026-12-02 18:00`` / ISO 串解析成 datetime。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time(23, 59, 59) if end_of_day else time())
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("/", "-").replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if end_of_day and len(str(value).strip()) <= 10:
        return datetime.combine(parsed.date(), time(23, 59, 59))
    return parsed


def expiry_at(row: dict[str, Any]) -> datetime | None:
    return parse_datetime(row.get("有效期至"), end_of_day=True)


def is_expired(row: dict[str, Any], at: datetime | None = None) -> bool:
    expiry = expiry_at(row)
    return bool(expiry and (at or datetime.now()) > expiry)


def next_batch_no(rows: list[dict[str, Any]]) -> str:
    """按已有交接单给出下一批送标批次号：BATCH-0001、BATCH-0002……"""
    batch = 0
    for row in rows:
        value = str(row.get("返标批次") or "")
        if value.startswith("BATCH-"):
            try:
                batch = max(batch, int(value.split("-", 1)[1]))
            except ValueError:
                continue
    return f"BATCH-{batch + 1:04d}"


def find_equipment(no: str) -> dict[str, Any] | None:
    wanted = str(no or "").strip()
    if not wanted:
        return None
    return next(
        (row for row in store.rows(EQUIPMENT_MODULE) if equipment_no(row) == wanted),
        None,
    )


def handover_devices(row: dict[str, Any]) -> list[str]:
    """交接单上的设备编号；兼容只有拼接字符串的历史记录。"""
    listed = row.get("设备编号清单")
    if isinstance(listed, (list, tuple)) and listed:
        return [str(no).strip() for no in listed if str(no).strip()]
    raw = str(row.get("设备清单") or row.get("仪器编号") or "")
    return [part.strip(STRIP_CHARS) for part in raw.replace("，", "、").replace(",", "、").split("、") if part.strip()]


def handovers_for(no: str, *, active_only: bool = True) -> list[dict[str, Any]]:
    wanted = str(no or "").strip()
    rows = [
        row for row in store.rows(HANDOVER_MODULE)
        if wanted in handover_devices(row)
    ]
    if active_only:
        rows = [row for row in rows if row.get("status") in ACTIVE_HANDOVER_STATUSES]
    return rows


def tests_for_equipment(no: str, statuses: Iterable[str] | None = None) -> list[dict[str, Any]]:
    wanted = str(no or "").strip()
    allowed = tuple(statuses) if statuses else None
    rows = [
        row for row in store.rows(TEST_MODULE)
        if str(row.get("实际设备号") or "").strip() == wanted
    ]
    if allowed:
        rows = [row for row in rows if row.get("status") in allowed]
    return rows


def active_claims(no: str) -> list[dict[str, Any]]:
    return tests_for_equipment(no, ACTIVE_TEST_STATUSES)


def claims_by(no: str, *, exclude_id: int | None = None) -> list[dict[str, Any]]:
    """其他测试记录在该设备上的“正在使用”受领，用于开测/改约防重。"""
    return [
        row for row in active_claims(no)
        if row.get("id") != exclude_id
    ]


def claim_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "测试记录id": row.get("id"),
        "测试编号": row.get("测试编号"),
        "操作人": row.get("操作人"),
        "受领人": row.get("受领人") or row.get("操作人"),
        "受领时间": row.get("受领时间"),
        "实际设备号": row.get("实际设备号"),
        "预计占用开始": row.get("预计占用开始"),
        "预计占用结束": row.get("预计占用结束"),
    }


def booked_tests(no: str, *, exclude_id: int | None = None) -> list[dict[str, Any]]:
    wanted = str(no or "").strip()
    rows = [
        row for row in store.rows(TEST_MODULE)
        if str(row.get("预约设备") or "").strip() == wanted
        and row.get("status") == "待测试"
        and row.get("id") != exclude_id
    ]
    return rows


def occupying_tests(no: str, *, exclude_id: int | None = None) -> list[dict[str, Any]]:
    """已预约或已受领该设备、并给出占用时段的测试。

    返标排期要看的是“这段时间设备到底有没有人用”，既包括已预约待开测的，
    也包括现场试验员已经受领、正在实施的。
    """
    wanted = str(no or "").strip()
    rows = [
        row for row in store.rows(TEST_MODULE)
        if str(row.get("预约设备") or "").strip() == wanted
        and row.get("status") in ("待测试", "已测试")
        and row.get("id") != exclude_id
    ]
    return rows


def booking_window(row: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    return (
        parse_datetime(row.get("预计占用开始")),
        parse_datetime(row.get("预计占用结束")),
    )


def windows_overlap(
    start_a: datetime | None,
    end_a: datetime | None,
    start_b: datetime | None,
    end_b: datetime | None,
) -> bool:
    """两个占用时段是否重叠；缺时间时按占用同一设备处理。"""
    if not any((start_a, end_a, start_b, end_b)):
        return False
    if not all((start_a, end_a, start_b, end_b)):
        return True
    return start_a < end_b and start_b < end_a  # type: ignore[operator]


def booking_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "测试记录id": row.get("id"),
        "测试编号": row.get("测试编号"),
        "测试钻孔": row.get("测试钻孔"),
        "预约设备": row.get("预约设备"),
        "预计占用开始": row.get("预计占用开始"),
        "预计占用结束": row.get("预计占用结束"),
        "操作人": row.get("操作人"),
        "状态": row.get("status"),
    }


def device_blockers(
    row: dict[str, Any] | None,
    *,
    at: datetime | None = None,
    site: str | None = None,
    for_return: bool = False,
    exclude_test_id: int | None = None,
) -> list[str]:
    """返回设备当前不可用的原因；空列表表示可用。"""
    if row is None:
        return ["未在本工地设备台账登记"]
    if site is not None and row_site(row) != normalize_site(site):
        return [f"设备登记在其他工地（{row_site(row)}）"]
    if row.get("status") == "不合格":
        return ["设备已停用，不得安排返标，也不得作为候补"]
    allowed = RETURNABLE_CALIB_STATUSES if for_return else USABLE_CALIB_STATUSES
    if row.get("status") not in allowed:
        reason = "设备未标定" if row.get("status") == "待标定" else f"标定状态为{row.get('status')}"
        return [reason]
    if is_expired(row, at):
        return [f"标定有效期已于 {row.get('有效期至')} 到期"]
    active = handovers_for(equipment_no(row))
    if active:
        return [f"设备已在返标交接单 {active[0].get('交接单号')} 中（{active[0].get('status')}）"]
    claims = claims_by(equipment_no(row), exclude_id=exclude_test_id)
    if claims:
        claim = claim_summary(claims[0])
        return [f"设备已由测试 {claim['测试编号']} 受领（受领人 {claim['受领人']}）"]
    return []


def availability(
    no: str,
    *,
    at: datetime | None = None,
    site: str | None = None,
    exclude_test_id: int | None = None,
) -> dict[str, Any]:
    row = find_equipment(no)
    blockers = device_blockers(row, at=at, site=site, exclude_test_id=exclude_test_id)
    active_handovers = [
        {
            "id": item.get("id"),
            "交接单号": item.get("交接单号"),
            "返标批次": item.get("返标批次"),
            "status": item.get("status"),
            "返标日期": item.get("返标日期"),
            "返标时段": item.get("返标时段"),
            "候补设备": item.get("候补设备"),
            "经办人": item.get("经办人"),
        }
        for item in handovers_for(no)
    ]
    claims = [claim_summary(row) for row in active_claims(no)]
    bookings = [booking_summary(row) for row in booked_tests(no)]
    return {
        "仪器编号": no,
        "仪器名称": (row or {}).get("仪器名称"),
        "标定状态": (row or {}).get("status"),
        "有效期至": (row or {}).get("有效期至"),
        "所属工地": row_site(row) if row else None,
        "已登记": row is not None,
        "可用": not blockers,
        "不可用原因": blockers,
        "返标交接": active_handovers,
        "实际受领": claims,
        "预计占用时段": bookings,
        "候补设备": [] if blockers else qualified_substitutes(site or (row_site(row) if row else DEFAULT_SITE), exclude=[no]),
    }


def qualified_substitutes(
    site: str,
    *,
    exclude: Iterable[str] = (),
    at: datetime | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[dict[str, Any]]:
    """列出同工地、当前可用且未被预约占用的候补设备。"""
    excluded = {str(no).strip() for no in exclude}
    candidates: list[dict[str, Any]] = []
    for row in store.rows(EQUIPMENT_MODULE):
        no = equipment_no(row)
        if not no or no in excluded:
            continue
        if row_site(row) != normalize_site(site):
            continue
        if device_blockers(row, at=at, site=site):
            continue
        overlapping = any(
            windows_overlap(start, end, *booking_window(test))
            for test in booked_tests(no)
        )
        if overlapping:
            continue
        candidates.append(row)
    return candidates


def substitute_numbers(
    site: str,
    *,
    exclude: Iterable[str] = (),
    at: datetime | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[str]:
    return [
        equipment_no(row)
        for row in qualified_substitutes(site, exclude=exclude, at=at, start=start, end=end)
    ]

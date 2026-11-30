"""设备到期与返标交接的只读核对接口。

- ``/api/equipment_calib/availability?no=E-12``：某台设备现在能不能用、
  谁实际受领了、预计占用时段、可用候补；
- ``/api/equipment_calib/candidates``：本工地可用候补设备；
- ``/api/in_situ_test/{id}/availability``：开测前按测试记录回查预约设备；
- ``/api/return_handover/{id}``：交接单的核对视图（设备/候补/下一批再送）。

这些接口只读设备台账、返标交接单和原位测试预约，不改变状态。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.services import equipment_registry as registry
from app.services import service_for

router = APIRouter(prefix="/api", tags=["设备返标核对"])


@router.get("/equipment_calib/candidates", response_model=dict)
def equipment_candidates(
    site: str = Query(default="本工地"),
    exclude: str = Query(default=""),
) -> dict:
    excluded = [part.strip() for part in exclude.split(",") if part.strip()]
    items = registry.qualified_substitutes(site, exclude=excluded)
    return {
        "设备": [
            {
                "仪器编号": row.get("仪器编号"),
                "仪器名称": row.get("仪器名称"),
                "标定状态": row.get("status"),
                "有效期至": row.get("有效期至"),
                "所属工地": registry.row_site(row),
            }
            for row in items
        ]
    }


@router.get("/equipment_calib/availability", response_model=dict)
def equipment_availability_by_no(no: str = Query(...)) -> dict:
    """按仪器编号核对设备；前端核对面板直接按编号查询。"""
    return registry.availability(no)


@router.get("/equipment_calib/{entry_id}/availability", response_model=dict)
def equipment_availability(entry_id: int) -> dict:
    entry = service_for("equipment_calib").get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"标定记录 {entry_id} 不存在或已归档")
    return registry.availability(str(entry.get("仪器编号") or ""))


@router.get("/in_situ_test/{entry_id}/availability", response_model=dict)
def test_availability(entry_id: int, equipment: str = Query(default="")) -> dict:
    """开测前核对：这台测试预约/想用的设备现在能不能用、谁在受领、候补是谁。"""
    service = service_for("in_situ_test")
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"测试记录 {entry_id} 不存在或已归档")
    no = (equipment or entry.get("预约设备") or entry.get("实际设备号") or "").strip()
    if not no:
        raise HTTPException(status_code=400, detail="该测试尚未预约设备，请指定要核对的仪器编号")
    return registry.availability(
        str(no), site=registry.normalize_site(entry.get("所属工地")),
        exclude_test_id=entry.get("id"),
    )

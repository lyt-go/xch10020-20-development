"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import equipment, resource

# 固定路径（如 /api/equipment_calib/candidates）必须先于 /api/{module}/{entry_id} 注册。
ROUTERS = [equipment, resource]

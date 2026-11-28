"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import cross_module, lending, resource

# 固定路径（/api/cross、/api/lending）必须在 /api/{module}/{entry_id} 之前注册，
# 否则动态路径会抢先匹配。
ROUTERS = [cross_module, lending, resource]

"""业务路由汇总：协作路由必须先于通用资源路由注册，固定路径优先匹配。"""
from __future__ import annotations

from app.routers import collaboration, resource

ROUTERS = [collaboration, resource]

"""业务路由汇总：通用资源路由与批量送审专用路由按领域分派。"""
from __future__ import annotations

from app.routers import batch_review, resource

ROUTERS = [batch_review, resource]

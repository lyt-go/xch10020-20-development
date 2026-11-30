"""领域规则拒绝：把业务拒绝（而不是参数缺失）原样带到接口回执里。"""
from __future__ import annotations


class DomainError(Exception):
    """请求本身合法，但违反领域规则；路由层转换为 ok=False 的回执。"""

    def __init__(self, message: str, *, details: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or []

"""领域错误定义。内核只抛 DomainError，不抛裸异常。"""

from __future__ import annotations

from typing import Any


class DomainError(Exception):
    """领域内可预期的错误。

    code     机器可读错误码，前端据此给中文提示并定位字段
    message  面向用户的中文说明（为什么错、怎么改）
    detail   补充信息（允许为 None 或任意可 JSON 序列化的结构）
    """

    def __init__(self, code: str, message: str, detail: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "detail": self.detail}


def require(condition: bool, code: str, message: str, detail: Any = None) -> None:
    if not condition:
        raise DomainError(code, message, detail)
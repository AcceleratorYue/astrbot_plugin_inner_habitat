"""InnerHabitat 官方插件间服务协议（AstrBot 4.30.4+）。"""

from __future__ import annotations

from typing import Any, Protocol

try:
    from .service_compat import service_contract
except ImportError:  # pragma: no cover
    from service_compat import service_contract  # type: ignore[no-redef]


@service_contract("habitat-state")
class HabitatStateService(Protocol):
    """供 attention_gate、reply_budget、suanle_bushuo 等插件只读查询内生状态与调制量。"""

    async def status(self) -> dict[str, Any]:
        """返回内生情感场、昼夜节律、小屋与当前穿搭实时状态摘要。"""
        ...

    async def modulations(
        self,
        *,
        is_group: bool = False,
        is_admin: bool = False,
        is_urgent: bool = False,
    ) -> dict[str, Any]:
        """返回当前节律与情感对门控阈值偏移、回复预算倍率与回复欲望的实时调制量。"""
        ...

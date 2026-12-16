from typing import Any, Protocol

class HabitatStateService(Protocol):
    async def status(self) -> dict[str, Any]: ...
    async def modulations(
        self,
        *,
        is_group: bool = False,
        is_admin: bool = False,
        is_urgent: bool = False,
    ) -> dict[str, Any]: ...

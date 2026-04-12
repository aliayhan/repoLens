from typing import Protocol, runtime_checkable


@runtime_checkable
class ChatModel(Protocol):
    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
    ) -> str: ...

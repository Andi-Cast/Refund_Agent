from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RequestContext:
    email: str
    request_id: str
    variant: Literal["guarded", "agentic"]

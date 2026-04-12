from dataclasses import dataclass, field
from typing import Optional


@dataclass
class EvidenceChunk:
    source_type: str          # code | doc | config
    provenance_class: str
    path: str
    content: str
    symbol: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    metadata: dict = field(default_factory=dict)

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class DocumentChunk:
    file_name: str
    file_suffix: str
    file_full_path: str          # relative to repo root, POSIX slashes
    file_size_bytes: int
    file_checksum: str           # SHA-256 of raw file bytes
    file_provenance: str         # e.g. "Markdown Document", "PDF Document"
    file_language: str           # e.g. "en"
    chunk_no: int                # 1-indexed
    chunk_total: int
    chunk_words: int
    chunk_text: str
    embedding_text: str
    # Optional / deferred
    file_authors: Optional[str] = None
    file_date: Optional[str] = None
    file_provenance_sub: Optional[str] = None
    chunk_header_categories: Optional[list[str]] = None
    chunk_origin_page: Optional[int] = None
    chunk_origin_line_start: Optional[int] = None
    chunk_origin_line_end: Optional[int] = None
    model: str = ""
    model_main_responsibilities: list[str] = field(default_factory=list)
    model_keywords: list[str] = field(default_factory=list)

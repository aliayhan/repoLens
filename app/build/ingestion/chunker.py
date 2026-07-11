import re


def chunk_text(text: str, chunk_size: int = 1500, overlap: int = 200) -> list[str]:
    """
    Split text into overlapping chunks.
    Tries to break at paragraph or sentence boundaries.
    """
    text = text.strip()
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    chunks: list[str] = []
    start = 0

    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunk = text[start:end]

        if end < len(text):
            # Prefer to end at a double-newline (paragraph)
            para_break = chunk.rfind("\n\n")
            if para_break > chunk_size // 2:
                end = start + para_break + 2
                chunk = text[start:end]
            else:
                # Fall back to single newline
                line_break = chunk.rfind("\n")
                if line_break > chunk_size // 2:
                    end = start + line_break + 1
                    chunk = text[start:end]
                else:
                    # Fall back to sentence boundary
                    sentence_break = max(chunk.rfind(". "), chunk.rfind("? "), chunk.rfind("! "))
                    if sentence_break > chunk_size // 2:
                        end = start + sentence_break + 2
                        chunk = text[start:end]

        stripped = chunk.strip()
        if stripped:
            chunks.append(stripped)

        # If we just processed the final segment, stop.
        if end >= len(text):
            break

        start = end - overlap

    return chunks


def chunk_markdown(text: str, chunk_size: int = 1500, overlap: int = 200) -> list[tuple[str, str]]:
    """
    Split markdown into chunks, preserving section context.
    Returns list of (section_heading, chunk_text) tuples.
    """
    # Split on h2/h3 headings
    sections = re.split(r"(?m)^(#{1,3} .+)$", text)

    current_heading = "Overview"
    result: list[tuple[str, str]] = []

    for part in sections:
        part = part.strip()
        if not part:
            continue
        if re.match(r"^#{1,3} ", part):
            current_heading = part.lstrip("#").strip()
            continue
        for chunk in chunk_text(part, chunk_size, overlap):
            result.append((current_heading, chunk))

    return result

import re
from pathlib import Path


def parse(path: Path) -> str:
    """Extract plain text from a Markdown file, stripping images and HTML."""
    text = path.read_text(encoding="utf-8", errors="replace")
    # Remove HTML tags
    text = re.sub(r"<[^>]+>", "", text)
    # Remove image syntax ![alt](url)
    text = re.sub(r"!\[[^\]]*\]\([^\)]*\)", "", text)
    # Keep link text, remove URL: [text](url) -> text
    text = re.sub(r"\[([^\]]*)\]\([^\)]*\)", r"\1", text)
    # Remove code fences markers (keep content)
    text = re.sub(r"```[a-z]*\n", "", text)
    text = re.sub(r"```", "", text)
    return text.strip()

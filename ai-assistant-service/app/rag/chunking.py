from dataclasses import dataclass


@dataclass(frozen=True)
class TextChunk:
    index: int
    text: str
    character_count: int


def split_text(text: str, chunk_size: int, chunk_overlap: int) -> list[TextChunk]:
    if chunk_size < 1:
        raise ValueError("Chunk size must be greater than zero")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("Chunk overlap must be non-negative and smaller than chunk size")

    normalized = text.strip()
    if not normalized:
        return []

    chunks: list[TextChunk] = []
    start = 0
    while start < len(normalized):
        end = min(start + chunk_size, len(normalized))
        value = normalized[start:end].strip()
        if value:
            chunks.append(
                TextChunk(
                    index=len(chunks),
                    text=value,
                    character_count=len(value),
                )
            )
        if end == len(normalized):
            break
        start = end - chunk_overlap
    return chunks


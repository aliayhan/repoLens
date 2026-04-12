import logging
from openai import AsyncOpenAI
from app.config import settings

logger = logging.getLogger(__name__)

_client: AsyncOpenAI | None = None

_BATCH_SIZE = 100


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=settings.openai_api_key)
    return _client


class OpenAIEmbeddingService:
    def __init__(self):
        self._model = settings.openai_embedding_model
        self._dimensions = settings.openai_embedding_dimensions

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        client = _get_client()
        all_embeddings: list[list[float]] = []
        for i in range(0, len(texts), _BATCH_SIZE):
            batch = texts[i : i + _BATCH_SIZE]
            # Replace empty strings — OpenAI rejects them
            batch = [t if t.strip() else " " for t in batch]
            logger.debug("Embedding batch %d/%d", i // _BATCH_SIZE + 1, -(-len(texts) // _BATCH_SIZE))
            response = await client.embeddings.create(
                model=self._model,
                input=batch,
                dimensions=self._dimensions,
            )
            all_embeddings.extend(item.embedding for item in response.data)
        return all_embeddings

    async def embed_one(self, text: str) -> list[float]:
        results = await self.embed([text])
        return results[0]


_embedding_service: OpenAIEmbeddingService | None = None


def get_embedding_service() -> OpenAIEmbeddingService:
    global _embedding_service
    if _embedding_service is None:
        _embedding_service = OpenAIEmbeddingService()
    return _embedding_service

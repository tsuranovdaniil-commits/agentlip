"""Запись фрагментов документов в локальную векторную базу министерства."""
import hashlib
import uuid

from qdrant_client import QdrantClient
from qdrant_client.http.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    PointStruct,
    VectorParams,
)

from . import config

# Пространство имен для детерминированных id: один и тот же фрагмент одного и
# того же документа всегда получает один id, поэтому повторная индексация
# перезаписывает записи, а не плодит дубликаты.
_NAMESPACE = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Store:
    def __init__(self, url: str = None, collection: str = None):
        self.collection = collection or config.COLLECTION
        self.client = QdrantClient(url=url or config.QDRANT_URL, timeout=60)

    def ensure_collection(self):
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=VectorParams(
                    size=config.VECTOR_SIZE, distance=Distance.COSINE
                ),
            )
            return

        info = self.client.get_collection(self.collection)
        size = getattr(info.config.params.vectors, "size", None)
        if size != config.VECTOR_SIZE:
            raise RuntimeError(
                f"Коллекция '{self.collection}' создана с размерностью {size}, "
                f"а модуль работает с {config.VECTOR_SIZE}. Требуется миграция."
            )

    def delete_document(self, path: str):
        """Убирает прежние фрагменты документа перед переиндексацией."""
        self.client.delete(
            collection_name=self.collection,
            points_selector=FilterSelector(
                filter=Filter(
                    must=[FieldCondition(key="path", match=MatchValue(value=path))]
                )
            ),
        )

    def upsert_chunks(self, path: str, chunks: list[str], vectors: list[list[float]],
                      extra_payload: dict = None):
        points = []
        for index, (text, vector) in enumerate(zip(chunks, vectors)):
            payload = {
                "text": text,
                "path": path,
                "chunk_index": index,
                "ministry_id": config.MINISTRY_ID,
                # Ингест — не единственный поставщик данных в эту базу.
                "producer": config.PRODUCER,
            }
            if extra_payload:
                payload.update(extra_payload)
            points.append(
                PointStruct(
                    id=str(uuid.uuid5(_NAMESPACE, f"{path}#{index}")),
                    vector=vector,
                    payload=payload,
                )
            )
        if points:
            self.client.upsert(collection_name=self.collection, points=points)

    def search(self, vector: list[float], limit: int = 5) -> list:
        if not self.client.collection_exists(self.collection):
            return []
        return self.client.query_points(
            collection_name=self.collection, query=vector, limit=limit
        ).points

    def count(self) -> int:
        if not self.client.collection_exists(self.collection):
            return 0
        return self.client.count(collection_name=self.collection).count

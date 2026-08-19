"""
Qdrant Vector Memory Layer (RAM Cache) for AgentLip Global Server.
Provides fast semantic search with ACL filtering over public and permitted secret vectors.
"""

from typing import List, Dict, Any
from qdrant_client import QdrantClient
from qdrant_client.http.models import Distance, VectorParams, PointStruct, Filter, FieldCondition, MatchValue
from .acl import GlobalACL


class VectorRAMCache:
    def __init__(self, qclient: QdrantClient, vector_size: int = 1024):
        self.qclient = qclient
        self.vector_size = vector_size

    def ensure_collection(self, collection_name: str):
        if not self.qclient:
            return
        if not self.qclient.collection_exists(collection_name):
            self.qclient.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(size=self.vector_size, distance=Distance.COSINE),
            )

    def upsert_vector(
        self,
        collection_name: str,
        point_id: str,
        vector: List[float],
        payload: Dict[str, Any]
    ):
        if not self.qclient:
            return
        self.ensure_collection(collection_name)
        self.qclient.upsert(
            collection_name=collection_name,
            points=[PointStruct(id=point_id, vector=vector, payload=payload)]
        )

    def search_with_acl(
        self,
        query_vector: List[float],
        requester_ministry: str,
        public_collection: str,
        secret_collection: str,
        limit: int = 5
    ) -> Dict[str, List[Dict[str, Any]]]:
        if not self.qclient:
            return {"public_knowledge": [], "own_secret_knowledge": []}

        # 1. Поиск по публичной коллекции RAM
        public_hits = []
        if self.qclient.collection_exists(public_collection):
            public_hits = self.qclient.query_points(
                collection_name=public_collection,
                query=query_vector,
                limit=limit
            ).points

        # 2. Поиск по секретной коллекции с ACL фильтрацией (PRE-FILTERING)
        secret_hits = []
        if self.qclient.collection_exists(secret_collection):
            acl_filter = Filter(
                should=[
                    FieldCondition(key="classification", match=MatchValue(value="public")),
                    FieldCondition(key="owner", match=MatchValue(value=requester_ministry)),
                    FieldCondition(key="allowed_ministries", match=MatchValue(value=requester_ministry))
                ]
            )
            secret_hits = self.qclient.query_points(
                collection_name=secret_collection,
                query=query_vector,
                query_filter=acl_filter,
                limit=limit
            ).points

        def format_hits(hits):
            formatted = []
            for h in hits:
                p = h.payload
                owner = p.get("owner", "unknown")
                classification = p.get("classification", "public")
                allowed = p.get("allowed_ministries", [])

                if GlobalACL.can_access(classification, owner, allowed, requester_ministry):
                    formatted.append({
                        "text": p.get("text"),
                        "owner": owner,
                        "score": round(h.score, 4),
                        "is_latest": p.get("is_latest", True)
                    })
            return formatted

        return {
            "public_knowledge": format_hits(public_hits),
            "own_secret_knowledge": format_hits(secret_hits)
        }

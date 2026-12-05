from typing import List, Dict, Any, Optional
from urllib.parse import urlsplit, urlunsplit
from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qdrant_models
from app.config import get_settings
from app.utils.logger import logger

settings = get_settings()

PAYLOAD_INDEXES = {
    "is_active": qdrant_models.PayloadSchemaType.BOOL,
    "stock_count": qdrant_models.PayloadSchemaType.INTEGER,
    "category_id": qdrant_models.PayloadSchemaType.INTEGER,
    "base_price": qdrant_models.PayloadSchemaType.FLOAT,
}


def _build_qdrant_url(host: str, port: int, https: bool) -> str:
    endpoint = host.strip().rstrip("/")

    if "://" in endpoint:
        parsed = urlsplit(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("QDRANT_HOST must be a hostname or an HTTP(S) URL")
        return endpoint

    parsed = urlsplit(f"//{endpoint}")
    if not parsed.hostname:
        raise ValueError("QDRANT_HOST must be a hostname or an HTTP(S) URL")
    if parsed.port is None:
        netloc = f"{parsed.netloc}:{port}"
    else:
        netloc = parsed.netloc
    scheme = "https" if https else "http"
    return urlunsplit((scheme, netloc, parsed.path, parsed.query, parsed.fragment))


class VectorStoreService:
    """Quản lý collection và dữ liệu vector trên Qdrant."""

    def __init__(self):
        self.client = AsyncQdrantClient(
            url=_build_qdrant_url(
                settings.QDRANT_HOST,
                settings.QDRANT_PORT,
                settings.QDRANT_HTTPS,
            ),
            api_key=settings.QDRANT_API_KEY or None,
        )
        self.collection = settings.QDRANT_COLLECTION
        self.vector_size = settings.QDRANT_VECTOR_SIZE

    async def ensure_collection(self) -> None:
        """Create the collection and indexes required by recommendation filters."""
        try:
            collections = await self.client.get_collections()
            names = [c.name for c in collections.collections]
            if self.collection not in names:
                await self.client.create_collection(
                    collection_name=self.collection,
                    vectors_config=qdrant_models.VectorParams(
                        size=self.vector_size,
                        distance=qdrant_models.Distance.COSINE,
                    ),
                )
                logger.info(f"Qdrant collection '{self.collection}' created")
            else:
                logger.info(f"Qdrant collection '{self.collection}' exists")

            collection_info = await self.client.get_collection(
                collection_name=self.collection,
            )
            existing_indexes = collection_info.payload_schema or {}
            for field_name, field_schema in PAYLOAD_INDEXES.items():
                if field_name in existing_indexes:
                    continue
                await self.client.create_payload_index(
                    collection_name=self.collection,
                    field_name=field_name,
                    field_schema=field_schema,
                    wait=True,
                )
                logger.info(
                    "Qdrant payload index created for %s (%s)",
                    field_name,
                    field_schema,
                )
        except Exception as e:
            logger.error(f"Qdrant ensure_collection error: {e}")
            raise

    async def upsert_product(
        self,
        product_id: int,
        vector: List[float],
        payload: Dict[str, Any],
    ) -> None:
        """Thêm hoặc cập nhật vector của một sản phẩm."""
        try:
            await self.client.upsert(
                collection_name=self.collection,
                points=[
                    qdrant_models.PointStruct(
                        id=product_id,
                        vector=vector,
                        payload=payload,
                    )
                ],
            )
            logger.info(f"Qdrant upsert product_id={product_id}")
        except Exception as e:
            logger.error(f"Qdrant upsert error: {e}")
            raise

    async def search_similar(
        self,
        vector: List[float],
        limit: int = 20,
        exclude_ids: Optional[List[int]] = None,
        category_id: Optional[int] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Tìm các sản phẩm có vector tương tự."""
        try:
            must = [
                qdrant_models.FieldCondition(
                    key="is_active",
                    match=qdrant_models.MatchValue(value=True),
                ),
                qdrant_models.FieldCondition(
                    key="stock_count",
                    range=qdrant_models.Range(gt=0),
                )
            ]
            if category_id is not None:
                must.append(
                    qdrant_models.FieldCondition(
                        key="category_id",
                        match=qdrant_models.MatchValue(value=category_id),
                    )
                )
            if min_price is not None or max_price is not None:
                must.append(
                    qdrant_models.FieldCondition(
                        key="base_price",
                        range=qdrant_models.Range(gte=min_price, lte=max_price),
                    )
                )

            must_not = []
            if exclude_ids:
                must_not.append(qdrant_models.HasIdCondition(has_id=exclude_ids))
            query_filter = qdrant_models.Filter(must=must, must_not=must_not)

            result = await self.client.search(
                collection_name=self.collection,
                query_vector=vector,
                limit=limit,
                query_filter=query_filter,
                with_payload=True,
            )

            return [
                {
                    "product_id": hit.id,
                    "score": hit.score,
                    "payload": hit.payload or {},
                }
                for hit in result
            ]
        except Exception as e:
            logger.error(f"Qdrant search error: {e}")
            raise

    async def get_product_vector(self, product_id: int) -> Optional[List[float]]:
        """Lấy vector của một sản phẩm."""
        try:
            result = await self.client.retrieve(
                collection_name=self.collection,
                ids=[product_id],
                with_vectors=True,
            )
            if result:
                return result[0].vector
            return None
        except Exception as e:
            logger.error(f"Qdrant retrieve error: {e}")
            raise

    async def delete_product(self, product_id: int) -> None:
        try:
            await self.client.delete(
                collection_name=self.collection,
                points_selector=qdrant_models.PointIdsList(points=[product_id]),
            )
            logger.info(f"Qdrant delete product_id={product_id}")
        except Exception as e:
            logger.error(f"Qdrant delete error: {e}")
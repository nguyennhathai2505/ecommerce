import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from qdrant_client.http import models as qdrant_models

from app.services.vector_store_service import VectorStoreService


class VectorStorePayloadIndexTests(unittest.IsolatedAsyncioTestCase):
    async def test_ensure_collection_creates_missing_filter_indexes(self):
        with patch("app.services.vector_store_service.AsyncQdrantClient"):
            service = VectorStoreService()

        service.client.get_collections = AsyncMock(
            return_value=SimpleNamespace(
                collections=[SimpleNamespace(name=service.collection)]
            )
        )
        service.client.get_collection = AsyncMock(
            return_value=SimpleNamespace(payload_schema={})
        )
        service.client.create_payload_index = AsyncMock()

        await service.ensure_collection()

        created_indexes = {
            call.kwargs["field_name"]: call.kwargs["field_schema"]
            for call in service.client.create_payload_index.await_args_list
        }
        self.assertEqual(
            created_indexes,
            {
                "is_active": qdrant_models.PayloadSchemaType.BOOL,
                "stock_count": qdrant_models.PayloadSchemaType.INTEGER,
                "category_id": qdrant_models.PayloadSchemaType.INTEGER,
                "base_price": qdrant_models.PayloadSchemaType.FLOAT,
            },
        )


if __name__ == "__main__":
    unittest.main()

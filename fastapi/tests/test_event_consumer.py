import unittest
from unittest.mock import AsyncMock, MagicMock
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.interaction_event import InteractionEvent
from app.models.user_interaction import UserInteraction
from app.services.cache_service import CacheService
from app.services.vector_store_service import VectorStoreService
from app.workers.event_consumer import process_event


class EventConsumerTests(unittest.IsolatedAsyncioTestCase):
    async def test_event_is_saved_even_if_product_indexing_fails(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine)
        db = sessionmaker(bind=engine)()
        cache = MagicMock(spec=CacheService)
        cache.delete_pattern = AsyncMock()
        vector_store = MagicMock(spec=VectorStoreService)
        event = (
            b'{"event_id":"123e4567-e89b-42d3-a456-426614174001",'
            b'"type":"product.viewed","timestamp":"2026-11-18T12:00:00Z",'
            b'"user_id":null,"session_id":"session-1",'
            b'"anonymous_id":"123e4567-e89b-42d3-a456-426614174002",'
            b'"payload":{"product":{"product_id":7}},"version":1}'
        )

        try:
            with patch(
                "app.workers.event_consumer._sync_product",
                new=AsyncMock(side_effect=RuntimeError("Qdrant unavailable")),
            ):
                await process_event(event, db, None, vector_store, cache)

            self.assertEqual(db.query(InteractionEvent).count(), 1)
            self.assertEqual(
                db.query(InteractionEvent).one().event_type,
                "product.viewed",
            )
        finally:
            db.close()
            Base.metadata.drop_all(bind=engine)
            engine.dispose()

    async def test_duplicate_event_id_creates_only_one_interaction(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine)
        session_factory = sessionmaker(bind=engine)
        db = session_factory()
        cache = MagicMock(spec=CacheService)
        cache.delete_pattern = AsyncMock()
        vector_store = MagicMock(spec=VectorStoreService)
        event = (
            b'{"event_id":"123e4567-e89b-42d3-a456-426614174000",'
            b'"type":"cart.added","timestamp":"2026-11-18T12:00:00Z",'
            b'"user_id":42,"session_id":"session-1",'
            b'"anonymous_id":null,"payload":{"product_id":7,"quantity":1},'
            b'"version":1}'
        )

        try:
            await process_event(event, db, None, vector_store, cache)
            await process_event(event, db, None, vector_store, cache)

            self.assertEqual(db.query(InteractionEvent).count(), 1)
            self.assertEqual(db.query(UserInteraction).count(), 1)
            self.assertEqual(
                db.query(UserInteraction).one().interaction_type,
                "add_to_cart",
            )
            cache.delete_pattern.assert_awaited_once()
        finally:
            db.close()
            Base.metadata.drop_all(bind=engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()

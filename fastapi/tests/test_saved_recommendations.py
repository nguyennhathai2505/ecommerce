import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.product_feature import ProductFeature
from app.models.recommendation import Recommendation
from app.routers.recommendations import (
    _persist_similar_for_identity,
    _recommend_for_identity,
)
from app.schemas.recommendation import RecommendationResponse


class SavedRecommendationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.db = sessionmaker(bind=self.engine)()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        self.db.add_all(
            [
                ProductFeature(
                    id=1,
                    product_id=101,
                    name="Available",
                    product_type="CLOTH",
                    base_price=100,
                    stock_count=3,
                    is_active=True,
                ),
                ProductFeature(
                    id=2,
                    product_id=102,
                    name="Out of stock",
                    product_type="CLOTH",
                    base_price=100,
                    stock_count=0,
                    is_active=True,
                ),
            ]
        )
        self.db.add_all(
            [
                Recommendation(
                    id=1,
                    user_id=42,
                    product_id=101,
                    recommendation_type="personalized",
                    score=0.9,
                    reason="Dựa trên sản phẩm đã xem",
                    metadata_json={"name": "Available"},
                    created_at=now,
                    expires_at=now + timedelta(days=30),
                ),
                Recommendation(
                    id=2,
                    user_id=42,
                    product_id=102,
                    recommendation_type="personalized",
                    score=0.8,
                    created_at=now,
                    expires_at=now + timedelta(days=30),
                ),
                Recommendation(
                    id=3,
                    user_id=42,
                    product_id=101,
                    recommendation_type="personalized",
                    score=0.7,
                    created_at=now - timedelta(days=31),
                    expires_at=now - timedelta(days=1),
                ),
                Recommendation(
                    id=4,
                    anonymous_id="guest-identity",
                    product_id=101,
                    recommendation_type="personalized",
                    score=0.6,
                    reason="Gợi ý đã lưu cho khách",
                    created_at=now,
                    expires_at=now + timedelta(days=30),
                ),
            ]
        )
        self.db.commit()

    def tearDown(self):
        self.db.close()
        Base.metadata.drop_all(bind=self.engine)
        self.engine.dispose()

    async def test_next_visit_uses_saved_active_in_stock_recommendations(self):
        cache = AsyncMock()
        cache.get.return_value = None

        response = await _recommend_for_identity(
            db=self.db,
            cache=cache,
            embedding_service=None,
            llm_service=None,
            vector_store=None,
            limit=4,
            user_id=42,
            anonymous_id="guest-identity",
        )

        self.assertEqual(response.source, "database")
        self.assertEqual([item.product_id for item in response.items], [101])
        self.assertEqual(response.items[0].reason, "Dựa trên sản phẩm đã xem")
        cache.set.assert_awaited_once()

    async def test_authenticated_user_can_reuse_saved_guest_recommendations(self):
        cache = AsyncMock()
        cache.get.return_value = None
        response = await _recommend_for_identity(
            db=self.db,
            cache=cache,
            embedding_service=None,
            llm_service=None,
            vector_store=None,
            limit=4,
            user_id=99,
            anonymous_id="guest-identity",
        )

        self.assertEqual(response.source, "database")
        self.assertEqual(response.items[0].reason, "Gợi ý đã lưu cho khách")

    async def test_cached_recommendations_are_persisted_if_database_has_none(self):
        cache = AsyncMock()
        cache.get.return_value = {
            "items": [
                {
                    "product_id": 101,
                    "score": 0.9,
                    "reason": "Từ cache",
                    "metadata": {"name": "Available"},
                }
            ],
            "type": "personalized",
            "source": "rag",
            "generated_at": None,
        }

        with patch("app.routers.recommendations._record_recommendations") as record:
            response = await _recommend_for_identity(
                db=self.db,
                cache=cache,
                embedding_service=None,
                llm_service=None,
                vector_store=None,
                limit=4,
                user_id=84,
            )

        self.assertEqual(response.items[0].product_id, 101)
        record.assert_called_once()
        self.assertEqual(record.call_args.args[2], 84)

    async def test_similar_fallback_is_saved_for_identity_and_invalidates_personalized_cache(self):
        response = RecommendationResponse(
            items=[{"product_id": 101, "score": 0.9, "reason": "Tương tự"}],
            type="similar",
        )
        cache = AsyncMock()

        with patch("app.routers.recommendations._record_recommendations") as record:
            await _persist_similar_for_identity(
                self.db,
                cache,
                response,
                42,
                "guest-identity",
                101,
                10,
            )

        saved_response = record.call_args.args[1]
        self.assertEqual(saved_response.type, "personalized")
        self.assertEqual(record.call_args.args[2:4], (42, "guest-identity"))
        self.assertEqual(cache.delete_pattern.await_count, 2)


if __name__ == "__main__":
    unittest.main()

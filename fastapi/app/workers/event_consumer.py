import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, List

import aio_pika
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import Base, SessionLocal, engine
from app.models import InteractionEvent, ProductFeature, UserInteraction
from app.schemas.events import RecommendationEvent
from app.schemas.product import ProductSyncRequest
from app.services.cache_service import CacheService
from app.services.embedding_service import EmbeddingService
from app.services.vector_store_service import VectorStoreService
from app.utils.logger import logger
settings = get_settings()

EVENT_WEIGHTS = {
    "product.viewed": ("view", 0.2),
    "product.clicked": ("click", 1.0),
    "product.scrolled": ("view", 0.1),
    "cart.added": ("add_to_cart", 3.0),
    "cart.updated": ("add_to_cart", 2.0),
    "cart.removed": ("view", 0.1),
    "wishlist.added": ("wishlist", 2.0),
    "wishlist.removed": ("view", 0.1),
    "checkout.started": ("click", 2.0),
    "order.placed": ("purchase", 5.0),
    "recommendation.impressed": ("view", 0.1),
    "recommendation.clicked": ("click", 1.5),
    "product.rated": ("rating", 2.0),
}


def _products_in_event(event: RecommendationEvent) -> List[Dict[str, Any]]:
    payload = event.payload
    snapshots = []
    if isinstance(payload.get("product"), dict):
        snapshots.append(payload["product"])
    for item in payload.get("items", []):
        if isinstance(item, dict):
            if isinstance(item.get("product"), dict):
                snapshots.append(item["product"])
    return snapshots


def _interaction_products(event: RecommendationEvent) -> List[tuple[int, float]]:
    interaction_type, weight = EVENT_WEIGHTS[event.type]
    payload = event.payload
    if event.type == "order.placed":
        return [
            (int(item["product_id"]), weight * max(1, int(item.get("quantity", 1))))
            for item in payload.get("items", [])
            if isinstance(item, dict) and item.get("product_id")
        ]
    product_id = payload.get("product_id")
    if product_id is None:
        return []
    return [(int(product_id), weight)]


async def _sync_product(
    db: Session,
    snapshot: Dict[str, Any],
    embedding_service: EmbeddingService | None,
    vector_store: VectorStoreService,
) -> None:
    request = ProductSyncRequest.model_validate(snapshot)
    product = (
        db.query(ProductFeature)
        .filter(ProductFeature.product_id == request.product_id)
        .one_or_none()
    )
    fields = request.model_dump()
    if product is None:
        product = ProductFeature(**fields)
    else:
        for field, value in fields.items():
            setattr(product, field, value)

    product.text_for_embedding = EmbeddingService.build_product_text(
        name=product.name,
        product_type=product.product_type,
        base_price=float(product.base_price),
        colors=product.colors,
        sizes=product.sizes,
        stud_types=product.stud_types,
        silo=product.silo,
        sleeve_type=product.sleeve_type,
        description=product.description,
    )
    db.add(product)
    db.commit()
    db.refresh(product)

    if embedding_service is None:
        logger.warning(
            "Saved product %s from event, but Gemini is not configured for indexing",
            product.product_id,
        )
        return

    await vector_store.ensure_collection()
    vector = await embedding_service.embed_text(product.text_for_embedding)
    if len(vector) != settings.QDRANT_VECTOR_SIZE:
        raise ValueError(
            f"Embedding dimension {len(vector)} does not match "
            f"Qdrant dimension {settings.QDRANT_VECTOR_SIZE}."
        )
    await vector_store.upsert_product(
        product_id=product.product_id,
        vector=vector,
        payload={
            "product_id": product.product_id,
            "category_id": product.category_id,
            "name": product.name,
            "slug": product.slug,
            "product_type": product.product_type,
            "base_price": float(product.base_price),
            "description": product.description,
            "colors": product.colors,
            "sizes": product.sizes,
            "stud_types": product.stud_types,
            "silo": product.silo,
            "sleeve_type": product.sleeve_type,
            "stock_count": request.stock_count,
            "is_active": request.is_active,
        },
    )


async def process_event(
    body: bytes,
    db: Session,
    embedding_service: EmbeddingService | None,
    vector_store: VectorStoreService,
    cache: CacheService,
) -> None:
    event = RecommendationEvent.model_validate_json(body)
    event_id = str(event.event_id)
    if db.query(InteractionEvent.event_id).filter_by(event_id=event_id).first():
        return

    db.add(
        InteractionEvent(
            event_id=event_id,
            event_type=event.type,
            user_id=event.user_id,
            session_id=event.session_id,
            anonymous_id=str(event.anonymous_id) if event.anonymous_id else None,
            payload=event.payload,
            occurred_at=event.timestamp,
            received_at=datetime.now(timezone.utc),
        )
    )
    if event.user_id is not None and event.type in EVENT_WEIGHTS:
        interaction_type, _ = EVENT_WEIGHTS[event.type]
        for product_id, weight in _interaction_products(event):
            db.add(
                UserInteraction(
                    user_id=event.user_id,
                    product_id=product_id,
                    interaction_type=interaction_type,
                    weight=weight,
                )
            )

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if db.query(InteractionEvent.event_id).filter_by(event_id=event_id).first():
            return
        raise
    except Exception:
        db.rollback()
        raise

    for snapshot in _products_in_event(event):
        try:
            await _sync_product(db, snapshot, embedding_service, vector_store)
        except Exception:
            db.rollback()
            logger.exception(
                "Event %s was saved, but product snapshot indexing failed",
                event_id,
            )

    if event.user_id is not None:
        await cache.delete_pattern(
            f"recommendations:gemini:personalized:{event.user_id}:*"
        )
    if event.anonymous_id is not None:
        await cache.delete_pattern(
            f"recommendations:gemini:anonymous:{event.anonymous_id}:*"
        )
    if event.type == "catalog.product_synced":
        await cache.delete_pattern("recommendations:*")


async def consume() -> None:
    Base.metadata.create_all(bind=engine)
    cache = CacheService()
    await cache.connect()
    embedding_service = (
        EmbeddingService() if settings.GEMINI_API_KEY.strip() else None
    )
    vector_store = VectorStoreService()
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)

    try:
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=10)
        exchange = await channel.declare_exchange(
            settings.RABBITMQ_EXCHANGE,
            aio_pika.ExchangeType.TOPIC,
            durable=True,
        )
        retry_exchange = await channel.declare_exchange(
            settings.RABBITMQ_RETRY_EXCHANGE,
            aio_pika.ExchangeType.DIRECT,
            durable=True,
        )
        queue = await channel.declare_queue(
            settings.RABBITMQ_QUEUE,
            durable=True,
            arguments={
                "x-dead-letter-exchange": settings.RABBITMQ_DLX,
                "x-message-ttl": 86400000,
            },
        )
        await queue.bind(exchange, routing_key="#")
        retry_queue = await channel.declare_queue(
            f"{settings.RABBITMQ_QUEUE}.retry",
            durable=True,
            arguments={
                "x-message-ttl": 3000,
                "x-dead-letter-exchange": settings.RABBITMQ_EXCHANGE,
                "x-dead-letter-routing-key": "#",
            },
        )
        await retry_queue.bind(retry_exchange, routing_key="retry")
        dead_exchange = await channel.declare_exchange(
            settings.RABBITMQ_DLX,
            aio_pika.ExchangeType.FANOUT,
            durable=True,
        )
        dead_queue = await channel.declare_queue(
            f"{settings.RABBITMQ_QUEUE}.dlq",
            durable=True,
            arguments={"x-message-ttl": 2592000000},
        )
        await dead_queue.bind(dead_exchange)

        async with queue.iterator() as queue_iter:
            async for message in queue_iter:
                db = SessionLocal()
                try:
                    await process_event(
                        message.body,
                        db,
                        embedding_service,
                        vector_store,
                        cache,
                    )
                    await message.ack()
                except ValidationError:
                    logger.exception("Discarding invalid recommendation event")
                    await dead_exchange.publish(
                        aio_pika.Message(
                            body=message.body,
                            headers={"error": "schema_validation"},
                            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                        ),
                        routing_key="",
                    )
                    await message.ack()
                except Exception:
                    logger.exception("Recommendation event processing failed")
                    retries = int((message.headers or {}).get("x-retry-count", 0))
                    if retries >= 5:
                        await dead_exchange.publish(
                            aio_pika.Message(
                                body=message.body,
                                headers={"error": "max_retries", "x-retry-count": retries},
                                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                            ),
                            routing_key="",
                        )
                        await message.ack()
                    else:
                        await retry_exchange.publish(
                            aio_pika.Message(
                                body=message.body,
                                headers={
                                    "x-retry-count": retries + 1,
                                    "x-original-routing-key": message.routing_key,
                                },
                                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                            ),
                            routing_key="retry",
                        )
                        await message.ack()
                finally:
                    db.close()
    finally:
        await connection.close()
        await vector_store.client.close()
        await cache.close()
        if embedding_service:
            await embedding_service.close()


if __name__ == "__main__":
    asyncio.run(consume())

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import ValidationError
from sqlalchemy import desc, func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models.interaction_event import InteractionEvent
from app.models.product_feature import ProductFeature
from app.models.recommendation import Recommendation
from app.models.user_interaction import UserInteraction
from app.routers.dependencies import (
    get_cache_service,
    get_optional_embedding_service,
    get_optional_llm_service,
    get_vector_store_service,
)
from app.routers.service_auth import require_service_token
from app.schemas.recommendation import RecommendationResponse
from app.services.cache_service import CacheService
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LLMService
from app.services.vector_store_service import VectorStoreService
from app.utils.logger import logger

router = APIRouter(
    prefix="/api/v1/recommendations",
    tags=["recommendations"],
    dependencies=[Depends(require_service_token)],
)
settings = get_settings()
RECOMMENDATION_TTL_SECONDS = 600
RECOMMENDATION_RETENTION_SECONDS = 30 * 24 * 60 * 60


async def _cached_response(
    cache: CacheService,
    key: str,
) -> Optional[RecommendationResponse]:
    value = await cache.get(key)
    if value is None:
        return None

    try:
        response = RecommendationResponse.model_validate(value)
    except ValidationError:
        logger.warning("Ignoring invalid recommendation cache entry: %s", key)
        return None

    return response.model_copy(update={"source": "cache"})


async def _get_product_vector(
    product: ProductFeature,
    embedding_service: Optional[EmbeddingService],
    vector_store: VectorStoreService,
) -> List[float]:
    vector = await vector_store.get_product_vector(product.product_id)
    if vector is not None:
        return vector
    if embedding_service is None:
        raise RuntimeError("Product vector is missing and Gemini embeddings are disabled.")

    text = product.text_for_embedding or EmbeddingService.build_product_text(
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
    vector = await embedding_service.embed_text(text)
    if len(vector) != settings.QDRANT_VECTOR_SIZE:
        raise ValueError(
            f"Embedding dimension {len(vector)} does not match "
            f"Qdrant dimension {settings.QDRANT_VECTOR_SIZE}."
        )

    await vector_store.upsert_product(
        product.product_id,
        vector,
        {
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
            "stock_count": product.stock_count,
            "is_active": product.is_active,
        },
    )
    return vector


def _popular_items(
    db: Session,
    limit: int,
    exclude_ids: List[int],
    category_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    popular = (
        db.query(
            UserInteraction.product_id.label("product_id"),
            func.sum(UserInteraction.weight).label("score"),
        )
        .filter(
            UserInteraction.created_at
            >= datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)
        )
        .group_by(UserInteraction.product_id)
        .subquery()
    )
    query = (
        db.query(
            ProductFeature,
            func.coalesce(popular.c.score, 0.0).label("popularity"),
        )
        .outerjoin(popular, popular.c.product_id == ProductFeature.product_id)
        .filter(
            ProductFeature.is_active.is_(True),
            ProductFeature.stock_count > 0,
        )
    )
    if exclude_ids:
        query = query.filter(~ProductFeature.product_id.in_(exclude_ids))
    if category_id is not None:
        query = query.filter(ProductFeature.category_id == category_id)

    products = query.order_by(
        desc(func.coalesce(popular.c.score, 0.0)),
        ProductFeature.updated_at.desc(),
    ).limit(limit).all()
    return [
        {
            "product_id": product.product_id,
            "score": float(popularity),
            "reason": "Sản phẩm phổ biến, còn hàng",
            "metadata": {
                "name": product.name,
                "category_id": product.category_id,
                "base_price": float(product.base_price),
            },
        }
        for product, popularity in products
    ]


def _record_recommendations(
    db: Session,
    response: RecommendationResponse,
    user_id: Optional[int],
    anonymous_id: Optional[str],
    context: Dict[str, Any],
) -> None:
    if user_id is None and anonymous_id is None:
        return
    identity_filter = (
        Recommendation.user_id == user_id
        if user_id is not None
        else Recommendation.anonymous_id == anonymous_id
    )
    try:
        db.query(Recommendation).filter(
            identity_filter,
            Recommendation.recommendation_type == response.type,
        ).delete(synchronize_session=False)
        expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
            seconds=RECOMMENDATION_RETENTION_SECONDS
        )
        for item in response.items:
            db.add(
                Recommendation(
                    user_id=user_id,
                    anonymous_id=anonymous_id,
                    product_id=item.product_id,
                    recommendation_type=response.type,
                    score=item.score,
                    reason=item.reason,
                    metadata_json=item.metadata,
                    context=context,
                    expires_at=expires_at,
                )
            )
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Could not persist generated recommendations")
        raise


async def _persist_similar_for_identity(
    db: Session,
    cache: CacheService,
    response: RecommendationResponse,
    user_id: Optional[int],
    anonymous_id: Optional[str],
    product_id: int,
    category_id: Optional[int],
) -> None:
    if user_id is None and anonymous_id is None:
        return

    personalized = response.model_copy(update={"type": "personalized"})
    _record_recommendations(
        db,
        personalized,
        user_id,
        anonymous_id,
        {
            "seed_product_id": product_id,
            "category_id": category_id,
            "source": "similar",
        },
    )
    if user_id is not None:
        await cache.delete_pattern(
            f"recommendations:gemini:personalized:{user_id}:*"
        )
    if anonymous_id is not None:
        await cache.delete_pattern(
            f"recommendations:gemini:anonymous:{anonymous_id}:*"
        )


def _saved_recommendations(
    db: Session,
    user_id: Optional[int],
    anonymous_id: Optional[str],
    limit: int,
) -> Optional[RecommendationResponse]:
    if user_id is None and anonymous_id is None:
        return None

    query = (
        db.query(Recommendation)
        .join(
            ProductFeature,
            ProductFeature.product_id == Recommendation.product_id,
        )
        .filter(
            Recommendation.recommendation_type == "personalized",
            Recommendation.expires_at
            > datetime.now(timezone.utc).replace(tzinfo=None),
            ProductFeature.is_active.is_(True),
            ProductFeature.stock_count > 0,
        )
    )

    def load_for_identity(identity_query):
        return (
            identity_query.order_by(Recommendation.id.asc())
            .limit(limit)
            .all()
        )

    if user_id is not None:
        saved = load_for_identity(query.filter(Recommendation.user_id == user_id))
        if not saved and anonymous_id is not None:
            saved = load_for_identity(
                query.filter(
                    Recommendation.user_id.is_(None),
                    Recommendation.anonymous_id == anonymous_id,
                )
            )
    else:
        saved = load_for_identity(
            query.filter(
                Recommendation.user_id.is_(None),
                Recommendation.anonymous_id == anonymous_id,
            )
        )
    if not saved:
        return None

    generated_at = saved[0].created_at
    return RecommendationResponse(
        items=[
            {
                "product_id": item.product_id,
                "score": item.score or 0.0,
                "reason": item.reason,
                "metadata": item.metadata_json,
            }
            for item in saved
        ],
        type="personalized",
        source="database",
        generated_at=generated_at.isoformat() if generated_at else None,
    )


async def _rank_candidates(
    context: str,
    candidates: List[Dict[str, Any]],
    limit: int,
    llm_service: Optional[LLMService],
) -> List[Dict[str, Any]]:
    if not candidates:
        return []
    if llm_service is not None:
        return await llm_service.rerank_products(
            context=context,
            candidates=candidates,
            top_k=limit,
        )

    return [
        {
            "product_id": candidate["product_id"],
            "score": float(candidate.get("score", 0.0)),
            "reason": "Tương tự với hành vi và sản phẩm bạn quan tâm",
            "metadata": candidate.get("payload", {}),
        }
        for candidate in candidates[:limit]
    ]


def _response(
    items: List[Dict[str, Any]],
    recommendation_type: str,
    source: str,
) -> RecommendationResponse:
    return RecommendationResponse(
        items=items,
        type=recommendation_type,
        source=source,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )


async def _recommend_for_identity(
    *,
    db: Session,
    cache: CacheService,
    embedding_service: Optional[EmbeddingService],
    llm_service: Optional[LLMService],
    vector_store: VectorStoreService,
    limit: int,
    user_id: Optional[int] = None,
    anonymous_id: Optional[str] = None,
) -> RecommendationResponse:
    cache_identity = str(user_id) if user_id is not None else str(anonymous_id)
    cache_key = f"recommendations:gemini:{'personalized' if user_id else 'anonymous'}:{cache_identity}:{limit}"
    saved = _saved_recommendations(db, user_id, anonymous_id, limit)
    if saved is not None:
        await cache.set(
            cache_key,
            saved.model_dump(mode="json"),
            ttl=RECOMMENDATION_TTL_SECONDS,
        )
        return saved

    cached = await _cached_response(cache, cache_key)
    if cached is not None:
        if cached.items:
            _record_recommendations(
                db,
                cached,
                user_id,
                anonymous_id,
                {
                    "user_id": user_id,
                    "anonymous_id": anonymous_id,
                    "source": "cache",
                },
            )
        return cached

    if user_id is not None:
        history = (
            db.query(UserInteraction)
            .filter(UserInteraction.user_id == user_id)
            .order_by(UserInteraction.created_at.desc())
            .limit(50)
            .all()
        )
        product_ids = list(dict.fromkeys(item.product_id for item in history))
        purchased_ids = list(
            db.query(UserInteraction.product_id)
            .filter(
                UserInteraction.user_id == user_id,
                UserInteraction.interaction_type == "purchase",
            )
            .distinct()
            .all()
        )
        purchased_ids = [product_id for (product_id,) in purchased_ids]
    else:
        events = (
            db.query(InteractionEvent)
            .filter(InteractionEvent.anonymous_id == anonymous_id)
            .order_by(InteractionEvent.occurred_at.desc())
            .limit(50)
            .all()
        )
        purchased_events = (
            db.query(InteractionEvent)
            .filter(
                InteractionEvent.anonymous_id == anonymous_id,
                InteractionEvent.event_type == "order.placed",
            )
            .all()
        )
        product_ids = []
        purchased_ids = []
        for event in purchased_events:
            purchased_ids.extend(
                int(item["product_id"])
                for item in event.payload.get("items", [])
                if isinstance(item, dict) and item.get("product_id")
            )
        for event in events:
            product_id = event.payload.get("product_id")
            if product_id:
                product_ids.append(int(product_id))
        product_ids = list(dict.fromkeys(product_ids))
        purchased_ids = list(dict.fromkeys(purchased_ids))

    products = (
        db.query(ProductFeature)
        .filter(ProductFeature.product_id.in_(product_ids))
        .all()
        if product_ids
        else []
    )
    product_by_id = {product.product_id: product for product in products}
    seed_products = [
        product_by_id[product_id]
        for product_id in product_ids
        if product_id in product_by_id
    ][:3]
    excluded = list(dict.fromkeys(product_ids + purchased_ids))
    context_data = {
        "user_id": user_id,
        "anonymous_id": anonymous_id,
        "seed_product_ids": product_ids[:20],
        "excluded_purchased_ids": purchased_ids,
    }

    source = "rag"
    items: List[Dict[str, Any]] = []
    if seed_products and embedding_service is not None:
        try:
            await vector_store.ensure_collection()
            combined: Dict[int, Dict[str, Any]] = {}
            for product in seed_products:
                vector = await _get_product_vector(
                    product,
                    embedding_service,
                    vector_store,
                )
                candidates = await vector_store.search_similar(
                    vector=vector,
                    limit=max(limit * 4, limit),
                    exclude_ids=excluded,
                    category_id=product.category_id,
                    min_price=float(product.base_price) * 0.5,
                    max_price=float(product.base_price) * 2.0,
                )
                for candidate in candidates:
                    candidate_id = int(candidate["product_id"])
                    current = combined.get(candidate_id)
                    if current is None or candidate["score"] > current["score"]:
                        combined[candidate_id] = candidate
            candidates = sorted(
                combined.values(),
                key=lambda candidate: candidate["score"],
                reverse=True,
            )
            context = "Recently interacted with: " + ", ".join(
                product.name for product in seed_products
            )
            items = await _rank_candidates(context, candidates, limit, llm_service)
        except Exception:
            logger.exception("RAG personalized retrieval failed; using popular fallback")

    if not items:
        source = "popular"
        items = _popular_items(db, limit, excluded)

    response = _response(items, "personalized", source)
    _record_recommendations(db, response, user_id, anonymous_id, context_data)
    await cache.set(
        cache_key,
        response.model_dump(mode="json"),
        ttl=RECOMMENDATION_TTL_SECONDS,
    )
    return response


@router.get("/similar/{product_id}", response_model=RecommendationResponse)
async def recommend_similar_products(
    product_id: int = Path(gt=0),
    limit: int = Query(default=5, ge=1, le=50),
    user_id: Optional[int] = Query(default=None, gt=0),
    anonymous_id: Optional[UUID] = Query(default=None),
    db: Session = Depends(get_db),
    cache: CacheService = Depends(get_cache_service),
    embedding_service: Optional[EmbeddingService] = Depends(get_optional_embedding_service),
    llm_service: Optional[LLMService] = Depends(get_optional_llm_service),
    vector_store: VectorStoreService = Depends(get_vector_store_service),
) -> RecommendationResponse:
    cache_key = f"recommendations:gemini:similar:{product_id}:{limit}"
    anonymous_identity = str(anonymous_id) if anonymous_id else None
    cached = await _cached_response(cache, cache_key)
    if cached is not None:
        await _persist_similar_for_identity(
            db,
            cache,
            cached,
            user_id,
            anonymous_identity,
            product_id,
            None,
        )
        return cached

    product = (
        db.query(ProductFeature)
        .filter(
            ProductFeature.product_id == product_id,
            ProductFeature.is_active.is_(True),
        )
        .one_or_none()
    )
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found.")

    source = "rag"
    items: List[Dict[str, Any]] = []
    if embedding_service is not None:
        try:
            await vector_store.ensure_collection()
            vector = await _get_product_vector(product, embedding_service, vector_store)
            price = float(product.base_price)
            candidates = await vector_store.search_similar(
                vector=vector,
                limit=max(limit * 4, limit),
                exclude_ids=[product_id],
                category_id=product.category_id,
                min_price=price * 0.5,
                max_price=price * 2.0,
            )
            items = await _rank_candidates(
                f"Similar to {product.name} ({product.product_type}).",
                candidates,
                limit,
                llm_service,
            )
        except Exception:
            logger.exception("Similar product retrieval failed; using popular fallback")

    if not items:
        source = "popular"
        items = _popular_items(
            db,
            limit,
            [product_id],
            category_id=product.category_id,
        )

    response = _response(items, "similar", source)
    await _persist_similar_for_identity(
        db,
        cache,
        response,
        user_id,
        anonymous_identity,
        product_id,
        product.category_id,
    )
    await cache.set(
        cache_key,
        response.model_dump(mode="json"),
        ttl=RECOMMENDATION_TTL_SECONDS,
    )
    return response


@router.get("/personalized/anonymous", response_model=RecommendationResponse)
async def recommend_for_anonymous(
    anonymous_id: UUID = Query(),
    limit: int = Query(default=5, ge=1, le=50),
    db: Session = Depends(get_db),
    cache: CacheService = Depends(get_cache_service),
    embedding_service: Optional[EmbeddingService] = Depends(get_optional_embedding_service),
    llm_service: Optional[LLMService] = Depends(get_optional_llm_service),
    vector_store: VectorStoreService = Depends(get_vector_store_service),
) -> RecommendationResponse:
    return await _recommend_for_identity(
        db=db,
        cache=cache,
        embedding_service=embedding_service,
        llm_service=llm_service,
        vector_store=vector_store,
        limit=limit,
        anonymous_id=str(anonymous_id),
    )


@router.get("/personalized/{user_id}", response_model=RecommendationResponse)
async def recommend_for_user(
    user_id: int = Path(gt=0),
    limit: int = Query(default=5, ge=1, le=50),
    db: Session = Depends(get_db),
    cache: CacheService = Depends(get_cache_service),
    embedding_service: Optional[EmbeddingService] = Depends(get_optional_embedding_service),
    llm_service: Optional[LLMService] = Depends(get_optional_llm_service),
    vector_store: VectorStoreService = Depends(get_vector_store_service),
) -> RecommendationResponse:
    return await _recommend_for_identity(
        db=db,
        cache=cache,
        embedding_service=embedding_service,
        llm_service=llm_service,
        vector_store=vector_store,
        limit=limit,
        user_id=user_id,
    )

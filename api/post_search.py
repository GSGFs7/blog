import logging
import re
from typing import List, Optional, TypedDict

from django.contrib.postgres.search import SearchQuery, SearchRank
from django.db.models import Case, F, Min, When
from jieba_rs_py import tokenize_query
from pgvector.django import CosineDistance

from api.models import Post, PostChunk
from api.tasks import generate_search_embedding_task

# only `post_search` function is useful
__all__ = ["post_search"]

RRF_K = 60
TECH_TERM = re.compile(r"[A-Za-z0-9_.+#-]+")
RELATIVE_CUTOFF = 0.3

logger = logging.getLogger(__name__)


class ScoreItem(TypedDict):
    id: int
    score: float


class LexicalItem(ScoreItem):
    title_match: int


class SearchResult(TypedDict):
    id: int
    hybrid_score: float


def perform_full_text_search(query: str) -> List[LexicalItem]:
    search_query = SearchQuery(tokenize_query(query), config="simple")
    tagged = Post.tags.through.objects.filter(tag__name__iexact=query).values("post_id")
    posts = Post.objects.order_by()
    matches = (
        posts.filter(pg_gin_search_vector=search_query)
        .values("pk")
        .union(posts.filter(title=query).values("pk"), tagged, all=True)
    )
    rows = (
        Post.objects.filter(status="published", pk__in=matches)
        .annotate(
            title_match=Case(
                When(title__iexact=query, then=2),
                When(title__icontains=query, then=1),
                default=0,
            ),
            score=SearchRank(F("pg_gin_search_vector"), search_query)
            + Case(When(pk__in=tagged, then=0.4), default=0.0),
        )
        .order_by("-title_match", "-score", "id")
        .values("id", "score", "title_match")
    )
    return [LexicalItem(**r) for r in rows]


def perform_semantic_search(query: str) -> Optional[List[ScoreItem]]:
    # try celery task whether available
    try:
        # TODO: eliminate anti-patterns
        #  celery: Fire and Forget
        query_embedding = generate_search_embedding_task.delay(query).get(timeout=1)
    except Exception as e:
        logger.warning(f"Search embedding task failed or timed out: {e}")
        return None

    # Group by post_id, and calculate the minimum distance
    # to the most matching block for each post.
    rows = list(
        PostChunk.objects.filter(post__status="published")
        .annotate(
            dist=CosineDistance("embedding", query_embedding),
        )
        .filter(dist__lt=0.60 if TECH_TERM.fullmatch(query) else 0.65)
        .values("post_id")
        .annotate(min_dist=Min("dist"))
        .order_by("min_dist", "post_id")
    )

    return [ScoreItem(id=r["post_id"], score=r["min_dist"]) for r in rows]


# TODO: asynchronization
def post_search(query: str) -> List[SearchResult]:
    query = query.strip()
    if not query:
        return []
    lexical = perform_full_text_search(query)
    semantic = perform_semantic_search(query) or []
    if not lexical and not semantic:
        return []

    lexical_weight = 0.5
    if TECH_TERM.fullmatch(query):
        lexical_weight = 0.85
    elif query.startswith(("如何", "怎么", "为什么")) or query.endswith(("?", "？")):
        lexical_weight = 0.35

    scores: dict[int, float] = {}
    for items, weight in ((lexical, lexical_weight), (semantic, 1 - lexical_weight)):
        for rank, item in enumerate(items, start=1):
            pk = item["id"]
            scores[pk] = scores.get(pk, 0.0) + weight / (RRF_K + rank)

    title_matches = {row["id"]: row["title_match"] for row in lexical}
    cutoff = max(scores.values()) * RELATIVE_CUTOFF if semantic else 0
    candidates = [
        SearchResult(id=pk, hybrid_score=score + title_matches.get(pk, 0) / RRF_K)
        for pk, score in scores.items()
        if score >= cutoff or title_matches.get(pk)
    ]
    return sorted(candidates, key=lambda row: (-row["hybrid_score"], row["id"]))

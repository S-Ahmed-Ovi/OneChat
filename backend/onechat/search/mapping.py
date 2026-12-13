"""Per-tenant index settings and mapping (Phase 0 §3.2). Schema changes bump SCHEMA_VERSION and go through
blue/green re-index; analyzer changes bump ANALYZER_VERSION."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

SCHEMA_VERSION = 1
ANALYZER_VERSION = 1


@dataclass(frozen=True)
class EmbeddingSpec:
    profile_id: str
    model_name: str
    dimension: int
    query_prefix: str = ""
    passage_prefix: str = ""
    normalize: bool = True


def _bn_chain(icu: bool, search: bool) -> dict[str, Any]:
    filters = (["icu_normalizer"] if icu else []) + [
        "lowercase", "decimal_digit", "indic_normalization", "bengali_normalization", "bn_stop", "bn_stem",
    ]
    return {
        "type": "custom",
        "char_filter": ["zwj_strip"],
        "tokenizer": "icu_tokenizer" if icu else "standard",
        "filter": filters,
    }


def index_body(*, tenant_id: str, generation: int, embedding: EmbeddingSpec, replicas: int = 0,
               icu: bool = True, now: datetime | None = None, standard_analyzer: bool = False) -> dict[str, Any]:
    """``standard_analyzer=True`` maps the main text fields with OpenSearch's ``standard`` analyzer. It exists only so
    the evaluation baseline can reproduce the previous pipeline; tenant indexes always use the Bangla chain."""
    created = (now or datetime.now(UTC)).isoformat()
    text_bn = ({"type": "text", "analyzer": "standard"} if standard_analyzer
               else {"type": "text", "analyzer": "oc_bn", "search_analyzer": "oc_bn_search"})
    return {
        "settings": {
            "index": {
                "number_of_shards": 1,
                "number_of_replicas": replicas,
                "refresh_interval": "1s",
                "knn": True,
                "max_result_window": 1000,
            },
            "analysis": {
                "char_filter": {"zwj_strip": {"type": "pattern_replace", "pattern": "[\\u200C\\u200D]", "replacement": ""}},
                "filter": {
                    "bn_stop": {"type": "stop", "stopwords": "_bengali_"},
                    "bn_stem": {"type": "stemmer", "language": "bengali"},
                    "en_stop": {"type": "stop", "stopwords": "_english_"},
                    "en_stem": {"type": "stemmer", "language": "light_english"},
                },
                "analyzer": {
                    "oc_bn": _bn_chain(icu, search=False),
                    "oc_bn_search": _bn_chain(icu, search=True),
                    "oc_en": {"type": "custom", "tokenizer": "standard", "filter": ["lowercase", "decimal_digit", "en_stop", "en_stem"]},
                    "oc_exact": {"type": "custom", "tokenizer": "standard",
                                 "filter": (["icu_normalizer"] if icu else []) + ["lowercase", "decimal_digit"]},
                },
                "normalizer": {"oc_kw": {"type": "custom", "filter": ["lowercase", "decimal_digit"]}},
            },
        },
        "mappings": {
            "dynamic": "strict",
            "_meta": {
                "schema_version": SCHEMA_VERSION,
                "analyzer_version": ANALYZER_VERSION,
                "analyzer_chain": "standard" if standard_analyzer else ("icu" if icu else "builtin"),
                "tenant_id": tenant_id,
                "generation": generation,
                "embedding_profile_id": embedding.profile_id,
                "embedding_model": embedding.model_name,
                "embedding_dim": embedding.dimension,
                "embedding_normalized": embedding.normalize,
                "query_prefix": embedding.query_prefix,
                "passage_prefix": embedding.passage_prefix,
                "created_at": created,
            },
            "properties": {
                "kind": {"type": "keyword"},
                "tenant_id": {"type": "keyword"},
                "doc_id": {"type": "keyword"},
                "chunk_id": {"type": "keyword"},
                "parent_id": {"type": "keyword"},
                "seq": {"type": "integer"},
                "source_type": {"type": "keyword"},
                "doc_title": {**text_bn, "fields": {"en": {"type": "text", "analyzer": "oc_en"},
                                                     "kw": {"type": "keyword", "normalizer": "oc_kw", "ignore_above": 512}}},
                "section_path": {**text_bn, "fields": {"en": {"type": "text", "analyzer": "oc_en"}}},
                "context_header": {"type": "text", "index": False},
                "text": {**text_bn, "fields": {"en": {"type": "text", "analyzer": "oc_en"},
                                                "exact": {"type": "text", "analyzer": "oc_exact"}}},
                "entities": {"type": "keyword", "normalizer": "oc_kw"},
                "numbers": {"type": "keyword"},
                "page": {"type": "integer"},
                "page_end": {"type": "integer"},
                "sheet": {"type": "keyword"},
                "url": {"type": "keyword", "index": False},
                "language": {"type": "keyword"},
                "content_hash": {"type": "keyword"},
                "token_count": {"type": "integer"},
                "kb_version": {"type": "long"},
                "created_at": {"type": "date"},
                "embedding": {
                    "type": "knn_vector",
                    "dimension": embedding.dimension,
                    "method": {"name": "hnsw", "engine": "lucene", "space_type": "innerproduct",
                               "parameters": {"m": 16, "ef_construction": 128}},
                },
            },
        },
    }

# Phase 4: Caching — what was built and what was measured

Design: Phase 0 §6 (layer order, keys, guards, invalidation, singleflight, replay). This note records the
implementation decisions and the measurements.

## Implementation

| Piece | Where | Notes |
|---|---|---|
| Keys, signature, personal-data check | `onechat/cache/keys.py` | Signature = numbers + entity values + codes + negation markers (EN, BN, Banglish), hashed into a TAG. |
| Store | `onechat/cache/store.py` | `RedisCacheStore` (Redis 8 query engine: one HNSW index per tenant, layer, model and dimension; filters inside the KNN query) and `MemoryCacheStore` (same semantics). One contract test suite runs against both. |
| Answer path | `onechat/cache/answer.py` | L0a FAQ exact → L1 → singleflight → one embedding (L4) → L0b FAQ semantic + L2 → pipeline with L3 → write-back. |
| Singleflight | `onechat/cache/singleflight.py` | In-process futures + Redis lock and a per-leader event stream; followers take over after 20 s of silence or a leader that ends without a final event. |
| FAQs | `onechat/services/faqs.py` | CRUD and CSV import; save-time translation of a missing side (numbers must survive); also indexed as knowledge (`doc_id faq:<id>`), including during blue/green rebuilds. |
| Metrics | `onechat/services/cache_stats.py` | Per-day Redis counters (3 days), hourly copy into `usage_daily` (migration 0005 adds lookups, L3 hits, saved tokens). |
| Thresholds | migration 0005, `onechat eval cache-thresholds` | Per embedding profile; workspaces can only raise them. |

Decisions beyond the Phase 0 design:

- The FAQ cache is keyed by kb version and cache epoch, and built lazily by the first request after a change (with a lock). FAQ entries are never out of date, and nothing has to rebuild them on every document upload.
- Semantic indexes include the embedding model and dimension in their names, so a model switch starts fresh indexes instead of mixing vectors.
- Hard delete erases the cache: the tenant's vector indexes are dropped and its key prefix deleted. TTL expiry alone would not be erasure.
- Cached retrieval (L3) stores the full result as JSON and builds new objects on every read (copy-on-read).

## Measured here (sandbox, offline)

Setup: in-memory search and cache store, hashing embedder, simulated LLM (0.8 s to first token, about 0.7 s to finish), 50 concurrent users × 20 questions, 96 distinct questions (gold set, paraphrases, FAQs) with skewed popularity. One CPU core.

| | Cache off | Cache on |
|---|---|---|
| Requests | 1,000 | 1,000 |
| Answered from cache | 0 % | 83.9 % (L1 81.9 %, FAQ 2.0 %) |
| LLM calls | 310 | 29 (−91 %) |
| Merged by singleflight | — | 75 requests |
| Cache-hit latency p50 / p95 / p99 | — | 0.3 / 0.5 / 0.6 ms |
| Wall time for the whole run | 54.0 s | 7.4 s |

How to read this: cache-hit latency is OneChat's own code with an in-memory store; Redis adds a network round trip (well under 1 ms on the same host), still far inside the 150 ms target. Live-path latencies in this run (seconds) come from the in-memory search engine saturating one CPU under 50 concurrent users. They say nothing about production retrieval, which runs in OpenSearch. The 84 % hit rate depends on the synthetic traffic mix.

Threshold calibration with the hashing embedder: τ = 0.918. 8 of 16 must-not-match pairs are blocked by the signature alone; the remaining collisions are below τ. 0 % of paraphrase pairs match, because character hashing does not capture meaning. Real paraphrase hit rates need a real embedding model.

## Needs your server

- Redis contract tests and API cache tests on Redis 8: `ONECHAT_TEST_REDIS_CACHE=1 pytest tests/unit/test_cache_store_contract.py tests/api/test_cache_api.py`.
- Threshold calibration with the real model: `onechat eval cache-thresholds --embedder profile:<name> --apply`.
- Latency with real Redis, OpenSearch and embeddings: `onechat bench stack --tenant acme-cloud --mock-llm`, then HTTP with `loadtest/locustfile.py`. These produce the p95 numbers for the targets (cache hit < 150 ms, FAQ < 200 ms, retrieval < 400 ms).

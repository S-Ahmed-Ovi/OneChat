# Phase 2: RAG core — decisions and measurements

Status: built. Retrieval quality on real embeddings has not been measured yet (see "Measurement status").

## Module map (`backend/onechat/rag`)

| Module | Job |
|---|---|
| `text.py` | NFC, zero-width removal, Bangla↔ASCII digits, words, numbers, codes |
| `lang.py` | Language detection and reply rule; rule-based Banglish→Bangla transliteration with a common-word list |
| `query.py` | Glossary expansion, entity patterns, intent, follow-up resolution; the `QueryAnalysis` shown in the playground |
| `document.py` | Block model; Markdown, text and CSV/TSV readers (PDF/Office/HTML/OCR in Phase 3) |
| `tokens.py`, `chunking.py` | Token-sized parent/child chunking with context headers, danda-aware sentences, tables and sheets |
| `embedding.py` | Hosted OpenAI-compatible, self-hosted TEI, hashing (tests only); prefixes, normalisation, batching, dimension check |
| `indexer.py` | Chunks → index documents → bulk; deterministic ids; old chunks of a document removed first |
| `retrieve.py` | One embed, one `_msearch` (kNN + raw BM25 + expanded BM25), RRF, metadata boost, rerank, MMR, parents |
| `rerank.py` | Lexical, hosted (Cohere/Jina or TEI wire), local ONNX; 900 ms guard with non-blocking fallback |
| `gate.py` | Pre-LLM confidence gate on raw evidence; grid calibration with a 2 % false-refusal cap |
| `prompting.py`, `verify.py`, `messages.py` | Guardrail-first prompt, tenant prompt lint, untrusted wrapping, sentinels, exact-value check, citations, localised fixed replies |
| `pipeline.py` | Orchestration and the event stream used by the playground (and the widget in Phase 5) |

## Decisions

- **Reply language.** Script beats everything for Bangla. Latin text is English or Banglish by function-word hits. In mixed sentences the grammatical frame decides (borrowed English nouns count half), so "আমার SSL certificate কবে expire হবে?" is Bangla. Short Latin follow-ups (≤ 3 words) keep the previous language; codes and numbers alone carry none.
- **Transliteration is approximate.** The rules cannot know where Bangla keeps the inherent vowel ("korbo" → কর্ব). Frequent words come from a built-in list, workspace terms from the glossary. Retrieval does not depend on the rules alone: the raw query also runs, and the embedding sees the original question.
- **Chunk sizes.** Children target 380 tokens with a hard maximum of min(480, 90 % of the model limit); parents up to 1,200 tokens. Without the model's tokenizer the count is a deliberate over-estimate, so chunks are smaller than the target rather than over the limit. The self-hosted embedder is called with `truncate=false`.
- **The gate never sees RRF.** Inputs are the best raw cosine (recovered from OpenSearch's Lucene inner-product score), lexical coverage of the question's content words, entity agreement and glossary scope. Thresholds belong to the embedding profile (migration 0003) because cosine distributions differ by model. Uncalibrated default: τ_low 0.30, τ_high 0.80, chosen to refuse only when vector and lexical evidence are both weak.
- **Exact numbers are verified before display.** For "how much / when / how many" questions the answer is buffered, every number must appear in the excerpts, and a failure becomes the localised "no answer" reply. Other answers stream, with the same check reported in debug.
- **Sentinels are never streamed.** Output is held until it can no longer be `__NO_ANSWER__` / `__OUT_OF_DOMAIN__`.
- **Tenant prompts** are versioned drafts; publishing requires a clean lint (≤ 8,000 characters, only allowed placeholders, no sentinels). Warnings (e.g. "use general knowledge") do not block, because the guardrail comes first and says nothing after it can relax it.
- **Entity patterns** reject nested repetition such as `(a+)+` to avoid catastrophic backtracking.

## Evaluation

- Demo corpus: `backend/onechat/demo/acme_cloud` (fictional Acme Cloud): 6 Markdown documents (2 in Bangla), 1 CSV, 3 FAQ pairs, 11 glossary terms, 4 entity patterns.
- Gold set: 78 questions — 66 in-domain (English 38, Bangla 15, Banglish 9, mixed 4; 4 of them are follow-ups) and 12 out-of-domain that must be refused.
- Baseline (`eval/baseline.py`): the previous pipeline's retrieval configuration (1,000-character chunks with 150 overlap, MiniLM-L12, standard analyzer, kNN 20 + 30 % best_fields, RRF, top 5, no gate).

### Measurement status

| Run | Where | Status |
|---|---|---|
| Offline (in-memory search, hashing embedder) | sandbox and CI | measured; checks logic only |
| Real OpenSearch + bge-m3 / e5 / hosted, v2 vs baseline | your server | not run yet — commands in README |
| Gate calibration per profile | your server | not run yet |
| Answers with an LLM (correctness, groundedness, latency) | your server | not run yet |

Offline numbers (in-memory search with simple stemming and a character-hash "embedding" that cannot match across scripts):

| Metric | Baseline | v2 |
|---|---|---|
| Recall@5 (66 in-domain) | 0.939 | 0.985 |
| Section recall@5 | 0.409 | 0.985 |
| MRR@10 | 0.844 | 0.960 |
| Cross-language recall@5 (4 questions) | 0.25 | 0.75 |
| Follow-up recall@5 (4 questions) | 0.75 | 1.00 |
| Gate, calibrated on this set: OOD refused / in-domain refused | no gate | 0.833 / 0.015 |

These numbers show that the v2 logic (section-aware chunks, expansion, follow-ups, gate) works as designed. They do not predict quality on real embeddings, and the small corpus makes recall easy for both pipelines.

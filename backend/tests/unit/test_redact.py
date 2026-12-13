"""Workspace users never see the model, token counts, token prices or model cost."""
from onechat.core.redact import HIDDEN_KEYS, for_tenant


def test_nested_model_token_and_cost_fields_are_removed():
    debug = {"llm": {"model_id": "large-2", "tokens_in": 120, "tokens_cached_in": 20, "tokens_out": 8, "cost_usd_est": 0.0003,
                     "ttft_ms": 690, "attempts": 1},
             "embedding_model": "bge-m3", "retrieval": {"reranker": "hosted:cohere:rerank-v3", "hits": [{"doc": "Billing", "cos": 0.8}]},
             "series": [{"day": "2026-12-01", "answers": 4, "tokens": 900, "cost_micros": 12}], "totals": {"cost_usd": 0.1, "answers": 4}}
    out = for_tenant(debug)
    assert out == {"llm": {"ttft_ms": 690, "attempts": 1}, "retrieval": {"reranker": "hosted", "hits": [{"doc": "Billing", "cos": 0.8}]},
                   "series": [{"day": "2026-12-01", "answers": 4}], "totals": {"answers": 4}}
    assert for_tenant({"reranker": "lexical"}) == {"reranker": "lexical"}
    assert for_tenant([{"model": "x"}, "text", 3]) == [{}, "text", 3]


def test_deny_list_covers_the_price_columns():
    assert {"input_micros_per_mtok", "output_micros_per_mtok", "cached_input_micros_per_mtok", "saved_tokens"} <= HIDDEN_KEYS

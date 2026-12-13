"""Token counting for chunk sizing.

The chunker must never exceed the embedding model's sequence limit silently. Two counters:

* ``HFTokenizerCounter`` — exact, using the model's own ``tokenizer.json`` through the ``tokenizers`` package
  (bge-m3 and multilingual-e5 ship one). Used when ``ONECHAT_TOKENIZER_DIR/<model>/tokenizer.json`` exists.
* ``PessimisticCounter`` — no files needed. It over-counts on purpose (one token per 3 Latin letters, per 2 Bangla
  code points, per 2 digits, per punctuation mark, plus 2 special tokens), so a chunk sized with it stays under
  the real limit. The over-count is not measured here; ``onechat tokens-check`` compares it with the real
  tokenizer on your documents (see README).

Hard limits are also enforced at embed time: the local embedding service is called with ``truncate=false`` so an
over-long input is an error, never a silently shortened vector.
"""
from __future__ import annotations

import math
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Protocol

_PIECE = re.compile(r"[ঀ-৿]+|[A-Za-z]+|[0-9০-৯]+|[^\s]")


class TokenCounter(Protocol):
    name: str

    def count(self, text: str) -> int: ...


class PessimisticCounter:
    name = "pessimistic-estimate"

    def count(self, text: str) -> int:
        n = 2
        for piece in _PIECE.findall(text):
            ch = piece[0]
            if "ঀ" <= ch <= "৿":
                n += math.ceil(len(piece) / 2)
            elif ch.isalpha():
                n += math.ceil(len(piece) / 3)
            elif ch.isdigit() or "০" <= ch <= "৯":
                n += math.ceil(len(piece) / 2)
            else:
                n += 1
        return n


class HFTokenizerCounter:
    def __init__(self, tokenizer_json: str | Path):
        from tokenizers import Tokenizer  # optional dependency
        self._tok = Tokenizer.from_file(str(tokenizer_json))
        self.name = f"hf:{Path(tokenizer_json).parent.name}"

    def count(self, text: str) -> int:
        return len(self._tok.encode(text).ids)


@lru_cache(maxsize=8)
def counter_for(model_name: str) -> TokenCounter:
    """Exact counter if the model's tokenizer file is available locally, else the pessimistic estimate."""
    root = os.environ.get("ONECHAT_TOKENIZER_DIR", "")
    if root:
        path = Path(root) / model_name.replace("/", "__") / "tokenizer.json"
        if path.is_file():
            try:
                return HFTokenizerCounter(path)
            except Exception:  # missing package or bad file: fall back, never fail ingestion for this
                pass
    return PessimisticCounter()

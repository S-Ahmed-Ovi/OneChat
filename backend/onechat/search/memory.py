"""In-memory stand-in for the OpenSearch calls OneChat makes. Tests and the offline evaluation smoke run only.

It supports exactly the subset the code uses: index/alias management, bulk/index/mget/delete_by_query/count, and
``_msearch`` with ``knn`` (brute force, Lucene inner-product score transform) and ``bool`` + ``multi_match``
best_fields BM25 with field boosts, ``minimum_should_match`` and ``term`` filters/boosts.

It is not OpenSearch: tokenisation is a simple word split with light suffix stripping, not the ICU + Bangla
analyzer chain. Numbers produced with it check pipeline logic, never retrieval quality.
"""
from __future__ import annotations

import copy
import math
import re
from collections import Counter, defaultdict
from typing import Any

from ..rag import text as T

_BN_SUFFIXES = sorted(["গুলোর", "গুলো", "গুলি", "দের", "েরা", "ের", "ের", "টির", "টার", "টি", "টা", "কে", "তে", "য়", "র", "ে", "ও"],
                      key=len, reverse=True)
_EN_SUFFIXES = ("ing", "ies", "es", "ed", "s")
_STOP = frozenset("the a an is are of to and or in on for with what how when where which who why do does can i my you your it this that be".split())


def analyze(text: str) -> list[str]:
    out = []
    for w in T.words(text):
        if w in _STOP:
            continue
        if T.is_bangla_word(w):
            for suf in _BN_SUFFIXES:
                if w.endswith(suf) and len(w) - len(suf) >= 2:
                    w = w[: -len(suf)]
                    break
        elif w.isalpha():
            for suf in _EN_SUFFIXES:
                if w.endswith(suf) and len(w) - len(suf) >= 3:
                    w = w[: -len(suf)]
                    break
        out.append(w)
    return out


def _field_text(src: dict, field: str) -> str:
    base = field.split(".")[0]
    v = src.get(base)
    if isinstance(v, list):
        return " ".join(map(str, v))
    return str(v or "")


def knn_score_from_inner_product(ip: float) -> float:
    """Lucene inner-product score as OpenSearch reports it."""
    return ip + 1.0 if ip > 0 else 1.0 / (1.0 - ip)


class _Index:
    def __init__(self, body: dict):
        self.body = body
        self.docs: dict[str, dict] = {}


class MemoryIndices:
    def __init__(self, store: MemorySearch):
        self._s = store
        self.indices: dict[str, dict] = {}       # name -> create body (compatible with the old test fake)
        self.aliases: dict[str, str] = {}

    async def exists(self, index):
        return index in self.indices

    async def create(self, index, body):
        if index in self.indices:
            raise ValueError(f"index {index} exists")
        self.indices[index] = body
        self._s.data[index] = _Index(body)

    async def delete(self, index):
        if "*" in index:
            raise ValueError("wildcard delete refused")
        self.indices.pop(index)
        self._s.data.pop(index, None)
        for a, i in list(self.aliases.items()):
            if i == index:
                del self.aliases[a]

    async def exists_alias(self, name):
        return name in self.aliases

    async def get_alias(self, name):
        return {self.aliases[name]: {"aliases": {name: {}}}}

    async def update_aliases(self, body):
        for action in body["actions"]:
            (op, spec), = action.items()
            if op == "add":
                self.aliases[spec["alias"]] = spec["index"]
            elif op == "remove":
                if self.aliases.get(spec["alias"]) != spec["index"]:
                    raise ValueError("alias does not point to that index")
                del self.aliases[spec["alias"]]

    async def get_mapping(self, index):
        target = self.aliases.get(index, index)
        return {target: {"mappings": self.indices[target]["mappings"]}}

    async def get(self, index, ignore_unavailable=False):
        prefix = index.rstrip("*")
        return {k: {} for k in self.indices if k.startswith(prefix)}

    async def refresh(self, index=None):
        return {}


class MemoryCluster:
    def __init__(self, store):
        self._s = store

    async def health(self):
        return {"active_shards": len(self._s.data)}


class MemorySearch:
    def __init__(self):
        self.data: dict[str, _Index] = {}
        self.indices = MemoryIndices(self)
        self.cluster = MemoryCluster(self)
        self.calls: list[str] = []

    # ------------------------------------------------------------------------------------------- helpers
    def _resolve(self, index: str) -> _Index:
        name = self.indices.aliases.get(index, index)
        if name not in self.data:
            raise KeyError(f"no such index {index}")
        return self.data[name]

    async def close(self):
        return None

    # ------------------------------------------------------------------------------------------- documents
    async def index(self, index, id, body, refresh=None):
        self._resolve(index).docs[id] = copy.deepcopy(body)
        return {"result": "created"}

    async def bulk(self, body, refresh=None, index=None):
        self.calls.append("bulk")
        errors = False
        items = []
        it = iter(body)
        for action in it:
            (op, meta), = action.items()
            target = self._resolve(meta.get("_index", index))
            if op in ("index", "create"):
                target.docs[meta["_id"]] = copy.deepcopy(next(it))
            elif op == "delete":
                target.docs.pop(meta["_id"], None)
            items.append({op: {"_id": meta["_id"], "status": 200}})
        return {"errors": errors, "items": items}

    async def mget(self, body, index):
        self.calls.append("mget")
        idx = self._resolve(index)
        out = []
        for i in body["ids"]:
            src = idx.docs.get(i)
            out.append({"_id": i, "found": src is not None, "_source": _strip(src) if src else None})
        return {"docs": out}

    async def delete_by_query(self, index, body, refresh=None, conflicts=None):
        idx = self._resolve(index)
        gone = [k for k, d in idx.docs.items() if _matches_filters(d, [body["query"]])]
        for k in gone:
            del idx.docs[k]
        return {"deleted": len(gone)}

    async def count(self, index, body=None):
        idx = self._resolve(index)
        q = (body or {}).get("query")
        return {"count": sum(1 for d in idx.docs.values() if q is None or _matches_filters(d, [q]))}

    # ------------------------------------------------------------------------------------------- search
    async def msearch(self, body, index=None):
        self.calls.append("msearch")
        responses = []
        for header, query in zip(body[0::2], body[1::2], strict=True):
            try:
                responses.append(self._search(self._resolve(header.get("index", index)), query))
            except KeyError as exc:
                responses.append({"error": {"type": "index_not_found_exception", "reason": str(exc)}, "status": 404})
        return {"responses": responses}

    def _search(self, idx: _Index, query: dict) -> dict:
        size = query.get("size", 10)
        q = query["query"]
        if "knn" in q:
            (field, spec), = q["knn"].items()
            filt = [spec["filter"]] if spec.get("filter") else []
            vec = spec["vector"]
            scored = []
            for i, d in idx.docs.items():
                if field not in d or not _matches_filters(d, filt):
                    continue
                ip = sum(a * b for a, b in zip(vec, d[field], strict=True))
                scored.append((knn_score_from_inner_product(ip), i))
            scored.sort(reverse=True)
            scored = scored[: min(spec["k"], size)]
        else:
            scored = self._bm25(idx, q)[:size]
        hits = [{"_id": i, "_score": s, "_source": _strip(idx.docs[i])} for s, i in scored]
        return {"hits": {"total": {"value": len(hits)}, "max_score": hits[0]["_score"] if hits else None, "hits": hits},
                "status": 200}

    def _bm25(self, idx: _Index, q: dict) -> list[tuple[float, str]]:
        b = q.get("bool", {"must": [q]})
        filters = b.get("filter", [])
        must = b.get("must", [])
        should = b.get("should", [])
        docs = {i: d for i, d in idx.docs.items() if _matches_filters(d, filters)}
        results = []
        stats = _Stats(docs)
        for i, d in docs.items():
            total = 0.0
            ok = True
            for m in must:
                if "multi_match" in m:
                    s = stats.multi_match(i, d, m["multi_match"])
                    if s is None:
                        ok = False
                        break
                    total += s
            if not ok:
                continue
            for s in should:
                if "term" in s:
                    (f, v), = s["term"].items()
                    val, boost = (v["value"], v.get("boost", 1.0)) if isinstance(v, dict) else (v, 1.0)
                    if _term_match(d, f, val):
                        total += boost
            if total > 0:
                results.append((total, i))
        results.sort(key=lambda x: (-x[0], x[1]))
        return results


class _Stats:
    K1, B = 1.2, 0.75

    def __init__(self, docs: dict[str, dict]):
        self.docs = docs
        self.cache: dict[tuple[str, str], list[str]] = {}
        self.df: dict[str, Counter] = defaultdict(Counter)
        self.avgdl: dict[str, float] = {}

    def tokens(self, i: str, d: dict, field: str) -> list[str]:
        key = (i, field)
        if key not in self.cache:
            self.cache[key] = analyze(_field_text(d, field))
        return self.cache[key]

    def _prep(self, field: str) -> None:
        if field in self.avgdl:
            return
        lengths = []
        for i, d in self.docs.items():
            toks = self.tokens(i, d, field)
            lengths.append(len(toks))
            for t in set(toks):
                self.df[field][t] += 1
        self.avgdl[field] = (sum(lengths) / len(lengths)) if lengths else 1.0

    def multi_match(self, i: str, d: dict, mm: dict) -> float | None:
        terms = list(dict.fromkeys(analyze(mm["query"])))
        if not terms:
            return None
        need = _min_should(mm.get("minimum_should_match"), len(terms))
        best = 0.0
        matched_any: set[str] = set()
        for spec in mm["fields"]:
            field, _, boost = spec.partition("^")
            boost_f = float(boost) if boost else 1.0
            self._prep(field)
            toks = self.tokens(i, d, field)
            tf = Counter(toks)
            n = len(self.docs)
            dl = len(toks) or 1
            score = 0.0
            for t in terms:
                if tf[t]:
                    matched_any.add(t)
                    idf = math.log(1 + (n - self.df[field][t] + 0.5) / (self.df[field][t] + 0.5))
                    score += idf * tf[t] * (self.K1 + 1) / (tf[t] + self.K1 * (1 - self.B + self.B * dl / self.avgdl[field]))
            best = max(best, score * boost_f)
        if len(matched_any) < need:
            return None
        return best


def _min_should(spec: str | None, n: int) -> int:
    if not spec:
        return 1
    m = re.fullmatch(r"(\d+)<(\d+)%", spec)
    if m:
        k, pct = int(m.group(1)), int(m.group(2))
        return n if n <= k else max(1, math.floor(n * pct / 100))
    if spec.endswith("%"):
        return max(1, math.floor(n * int(spec[:-1]) / 100))
    return int(spec)


def _term_match(d: dict, field: str, value: Any) -> bool:
    v = d.get(field)
    if isinstance(v, list):
        return value in v
    return v == value


def _matches_filters(d: dict, filters: list[dict]) -> bool:
    for f in filters:
        if "term" in f:
            (field, v), = f["term"].items()
            if not _term_match(d, field, v["value"] if isinstance(v, dict) else v):
                return False
        elif "terms" in f:
            (field, vals), = f["terms"].items()
            if not any(_term_match(d, field, x) for x in vals):
                return False
        elif "bool" in f:
            if not _matches_filters(d, f["bool"].get("filter", [])):
                return False
        elif "match_all" in f:
            continue
        else:
            raise ValueError(f"unsupported filter {f}")
    return True


def _strip(src: dict | None) -> dict | None:
    if src is None:
        return None
    return {k: copy.deepcopy(v) for k, v in src.items() if k != "embedding"}

"""Load an evaluation corpus directory: Markdown/CSV/TSV/TXT documents, tenant.json (settings, glossary, entity
patterns, FAQ) and gold_set.json. The demo corpus lives in onechat/demo/acme_cloud."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ..rag.document import ParsedDocument, parse_delimited, parse_markdown, parse_text
from ..rag.query import Vocabulary

DEMO_DIR = Path(__file__).resolve().parents[1] / "demo" / "acme_cloud"
FAQ_TITLE = "Frequently asked questions"


@dataclass
class CorpusDoc:
    filename: str
    parsed: ParsedDocument
    raw: bytes
    detected_type: str


@dataclass
class GoldItem:
    q: str
    lang: str
    category: str
    docs: list[str] = field(default_factory=list)
    sections: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    must_refuse: bool = False
    previous: str | None = None

    @property
    def in_domain(self) -> bool:
        return not self.must_refuse


@dataclass
class Corpus:
    docs: list[CorpusDoc]
    tenant: dict
    gold: list[GoldItem]

    @property
    def vocab(self) -> Vocabulary:
        return Vocabulary.from_rows(self.tenant.get("glossary", []), self.tenant.get("entity_patterns", []))


def faq_markdown(faq: list[dict]) -> str:
    lines = [f"# {FAQ_TITLE}", ""]
    for item in faq:
        q = " / ".join(x for x in (item.get("question_en"), item.get("question_bn")) if x)
        lines += [f"## {q}", ""]
        for a in (item.get("answer_en"), item.get("answer_bn")):
            if a:
                lines += [a, ""]
    return "\n".join(lines)


def parse_file(path: Path) -> CorpusDoc:
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    suffix = path.suffix.lower()
    if suffix == ".md":
        parsed, kind = parse_markdown(text), "md"
    elif suffix in (".csv", ".tsv"):
        parsed = parse_delimited(text, title=path.name, delimiter="\t" if suffix == ".tsv" else ",", sheet=path.stem)
        kind = suffix[1:]
    else:
        parsed, kind = parse_text(text, title=path.stem), "txt"
    return CorpusDoc(path.name, parsed, raw, kind)


def load_corpus(directory: str | Path = DEMO_DIR) -> Corpus:
    d = Path(directory)
    docs = [parse_file(p) for p in sorted(d.iterdir()) if p.suffix.lower() in (".md", ".csv", ".tsv", ".txt")]
    tenant = json.loads((d / "tenant.json").read_text(encoding="utf-8")) if (d / "tenant.json").exists() else {}
    if tenant.get("faq"):
        md = faq_markdown(tenant["faq"])
        faq = parse_markdown(md)
        faq.source_type = "faq"
        docs.append(CorpusDoc("faq.md", faq, md.encode(), "md"))
    gold_raw = json.loads((d / "gold_set.json").read_text(encoding="utf-8")) if (d / "gold_set.json").exists() else []
    gold = [GoldItem(q=g["q"], lang=g["lang"], category=g["category"], docs=g.get("docs", []), sections=g.get("sections", []),
                     facts=g.get("facts", []), must_refuse=bool(g.get("must_refuse")), previous=g.get("previous"))
            for g in gold_raw]
    return Corpus(docs, tenant, gold)

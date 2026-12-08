"""Document ingestion + BM25 retrieval with a *retrieval-layer* permission filter.

Stack choice (README): a local BM25 index over heading-level chunks. 102 short documents do not
need a vector store, and BM25 keeps retrieval deterministic and explainable in a trace.

Permission model (PROJECT-DESCRIPTION §12):
  * `audience: all` / no audience  -> readable by any authenticated caller
  * `audience: manager`            -> readable only if some employee's manager_id == caller id
  * any other audience value       -> fail closed (denied)
The filter runs BEFORE scoring: a restricted chunk is never scored, returned, or sent to the model.
"""
from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import config

STOP = set(
    "a an and are as at be by can do does for from has have how i if in is it its me my of on or our "
    "so that the their there this to was we what when where which who why will with you your about "
    "get got need needs".split()
)
TOKEN = re.compile(r"[a-z0-9]+")
DATE_PATTERNS = [
    re.compile(r"^last_updated:\s*(\S+)", re.M),
    re.compile(r"^Date:\s*(\d{4}-\d{2}-\d{2})", re.M),
    re.compile(r"^Effective date:\s*(\d{4}-\d{2}-\d{2})", re.M),
    re.compile(r"^Last updated:\s*(\d{4}-\d{2}-\d{2})", re.M),
]


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP and len(t) > 1]


@dataclass(frozen=True)
class Caller:
    employee_id: str
    group: str  # UG_REGULAR | UG_HR | UG_IT
    is_manager: bool
    name: str = ""

    @property
    def is_hr(self) -> bool:
        return self.group == "UG_HR"

    @property
    def is_it(self) -> bool:
        return self.group == "UG_IT"


def resolve_caller(conn: sqlite3.Connection, employee_id: str) -> Caller | None:
    """Caller identity is an application input; group and manager status come from the database,
    never from the model. Unknown caller -> None (callers must fail closed)."""
    row = conn.execute(
        "SELECT employee_id, full_name, user_group_id FROM employees WHERE employee_id = ?", (employee_id,)
    ).fetchone()
    if row is None:
        return None
    mgr = conn.execute("SELECT 1 FROM employees WHERE manager_id = ? LIMIT 1", (employee_id,)).fetchone()
    return Caller(row["employee_id"], row["user_group_id"], mgr is not None, row["full_name"])


@dataclass
class Chunk:
    doc_path: str
    collection: str
    audience: str | None
    title: str
    section: str
    text: str
    doc_date: str | None
    tokens: Counter = field(default_factory=Counter, repr=False)
    length: int = 0


@dataclass
class Hit:
    doc_path: str
    collection: str
    title: str
    section: str
    doc_date: str | None
    score: float
    text: str


def parse_front_matter(raw: str) -> tuple[dict, str]:
    if raw.startswith("---\n"):
        end = raw.find("\n---", 4)
        if end != -1:
            meta = {}
            for line in raw[4:end].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            return meta, raw[end + 4:].lstrip("\n")
    return {}, raw


def allowed(audience: str | None, caller: Caller | None) -> bool:
    """The single permission predicate. Fail closed for unknown callers/audiences inside a restricted collection."""
    if audience in (None, "", "all"):
        return caller is not None  # any authenticated caller
    if audience == "manager":
        return caller is not None and caller.is_manager
    return False


def _split_sections(body: str) -> list[tuple[str, str]]:
    parts = re.split(r"\n(?=##\s)", "\n" + body)
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        m = re.match(r"##\s+(.*)", p)
        out.append((m.group(1).strip() if m else "Overview", p))
    return out or [("Overview", body)]


def _pieces(text: str, limit: int = 1800) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ""
    for para in re.split(r"\n\s*\n", text):
        if cur and len(cur) + len(para) > limit:
            chunks.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        chunks.append(cur)
    return chunks


class Index:
    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir or config.DATA_DIR)
        self.chunks: list[Chunk] = []
        self.df: Counter = Counter()
        self.avg_len = 1.0
        self.docs: dict[str, dict] = {}
        self._build()

    def _build(self) -> None:
        root = self.data_dir / "documents"
        for path in sorted(root.rglob("*.md")):
            rel = path.relative_to(self.data_dir).as_posix()
            raw = path.read_text(encoding="utf-8")
            meta, body = parse_front_matter(raw)
            collection = meta.get("corpus") or path.parent.name
            # collection is the folder name; `corpus` front matter agrees with it where present
            collection = path.parent.name
            audience = meta.get("audience")  # preserved at ingest: no metadata, no filter
            title_m = re.search(r"^#\s+(.*)", body, re.M)
            title = title_m.group(1).strip() if title_m else path.stem.replace("_", " ")
            doc_date = None
            for pat in DATE_PATTERNS:
                m = pat.search(raw[:1500])
                if m:
                    doc_date = m.group(1)
                    break
            self.docs[rel] = {
                "title": title, "collection": collection, "audience": audience,
                "date": doc_date, "text": body,
            }
            for section, sec_text in _split_sections(body):
                for piece in _pieces(sec_text):
                    c = Chunk(rel, collection, audience, title, section, piece, doc_date)
                    weighted = f"{title} {title} {section} {section} {piece}"
                    c.tokens = Counter(tokenize(weighted))
                    c.length = sum(c.tokens.values())
                    self.chunks.append(c)
        for c in self.chunks:
            for t in c.tokens:
                self.df[t] += 1
        self.avg_len = sum(c.length for c in self.chunks) / max(len(self.chunks), 1)

    def _score(self, q_tokens: list[str], c: Chunk, k1: float = 1.4, b: float = 0.75) -> float:
        n = len(self.chunks)
        s = 0.0
        for t in set(q_tokens):
            f = c.tokens.get(t, 0)
            if not f:
                continue
            idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
            s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * c.length / self.avg_len))
        return s

    def restricted_collections(self, collections: set[str] | None = None) -> set[str]:
        return {
            c.collection for c in self.chunks
            if c.audience not in (None, "", "all") and (collections is None or c.collection in collections)
        }

    def search(
        self, query: str, caller: Caller | None, collections: set[str] | None = None, k: int = 5,
    ) -> tuple[list[Hit], list[str]]:
        """Return (hits, withheld_collections). Filtering happens BEFORE scoring."""
        q = tokenize(query)
        withheld = sorted(
            col for col in self.restricted_collections(collections)
            if not any(allowed(c.audience, caller) for c in self.chunks if c.collection == col)
        )
        pool = [
            c for c in self.chunks
            if (collections is None or c.collection in collections) and allowed(c.audience, caller)
        ]
        scored = [(self._score(q, c), c) for c in pool]
        scored = [(s, c) for s, c in scored if s > 0]
        scored.sort(key=lambda x: -x[0])
        # at most 2 chunks per document so one long doc does not crowd out the corroborating memo
        per_doc: Counter = Counter()
        hits: list[Hit] = []
        for s, c in scored:
            if per_doc[c.doc_path] >= 2:
                continue
            per_doc[c.doc_path] += 1
            hits.append(Hit(c.doc_path, c.collection, c.title, c.section, c.doc_date, round(s, 3), c.text))
            if len(hits) >= k:
                break
        return hits, withheld

    def readable(self, doc_path: str, caller: Caller | None) -> dict | None:
        d = self.docs.get(doc_path)
        if d is None or not allowed(d["audience"], caller):
            return None
        return d

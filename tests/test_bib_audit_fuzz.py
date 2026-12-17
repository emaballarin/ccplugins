"""Scenario fuzzer for the bib-audit kernel: the gate of spec S7.

Spec: `tests/bib_audit_spec.md`, section S7 (the
invariants come from S1–S5). Black-box: the kernel is driven only through
`audit` and `resolve`, and observed only through what a user sees — the
summary, the written `.bib`, the key map, `cache.json` and the requests that
reach the network.

- **Network.** `urllib.request.urlopen` is replaced by `Transport`: every
  request is answered from the recorded answers in
  `tests/fixtures/bibaudit_fuzz/answers/` (JSON keyed by "METHOD URL", plus the
  body for a POST) or by an injected fault. A batched request (Crossref DOI
  filter, doi.org's `doiRA`, DataCite's arXiv query, OpenAlex's DOI filter) is
  answered by composing the recorded single-item answers, so any batch the
  kernel forms can be replayed. An unknown request raises `MissingFixture`
  naming the URL — a `BaseException`, so the kernel cannot mistake it for a
  network error. Time is the kernel's `time` replaced by `FakeTime`: sleeps
  (backoff, Retry-After, pacing, the end-of-run pause) advance a virtual clock.
- **Sequences.** Per seed, 3–5 runs; before every run but the first, edits are
  drawn (title word changed, subtitle added, rekey, the key given to a
  different work, rules-version change, review answer); per run, the whole run
  is offline or every host draws a fault (healthy; 5xx for one or two attempts;
  persistent 503; 429 with Retry-After 10 or 3600; 403; timeout; body cut
  short; challenge page). All from `random.Random(seed)`.
- **Ground truth.** The corpus as the edits left it, in a fresh directory,
  audited once with a healthy network; memoised per corpus state.
- **Invariants** 1–9 of S7 are checked after every run (`check_*`); invariant
  6 audits a copy of the run's state with a healthy network and compares it with
  the ground truth. A failure is reported with its seed, the invariant, the run
  sequence and a shrunk shortest reproduction (`shrink`).

Decisions the spec leaves open, taken here and checked by the self-check:

- S7 makes the healthy result the expected one, so the invariants hold a run
  to its ground truth: a healthy-path defect (the ground truth itself wrong
  about the corpus) is `test_ground_truth_agrees_with_the_corpus`'s finding,
  reported once, not on every seed. What the corpus says still decides "another
  work" where the ground truth cannot: another corpus work's DOI (invariants 1
  and 4), and an entry's own DOIs, as far as its ground truth keeps them
  (invariants 5 and 8; `own_dois`).
- Invariant 6 compares written metadata without given names and without
  `journal`: S4 makes name evidence and journal authority notice-only (they
  never lower the level), so a run that settles an entry while they fail
  legitimately writes the names and journal as given.
- Invariant 3 does not apply to the run after a rules-version change (S5: the
  verdicts are rebuilt) nor to an entry with a review answer or an edit.
- Invariant 5 applies to settled entries (`metadata`/`final`): before the run
  that settles an entry the kernel cannot know which DOI is its own.
- Invariant 7's "refused" is taken conservatively from the requests seen: three
  consecutive retried-class failures (5xx, 429 without Retry-After, timeout,
  body cut short) to one host, or a Retry-After over 120 s; any other answer in
  between restarts the count. An offline run must send nothing.
- Invariant 8's identifiers are checked for entries untouched by an edit since
  the run before (a rekey keeps the content hash, so it is included).

Entry points: `pytest tests/test_bib_audit_fuzz.py` (CI seeds and the
self-check), and `python3 tests/test_bib_audit_fuzz.py --seeds 1000` (summary
table). `--record` fetches every request the fixtures lack from the live
services, healthy and paced, and stores it (no credential or contact header is
sent or kept); run it after a kernel change asks for new URLs."""

import argparse
import concurrent.futures
import contextlib
import copy
import email.message
import hashlib
import http.client
import importlib.util
import inspect
import io
import json
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
KERNEL = REPO / "plugins" / "ccscience" / "skills" / "bib-audit" / "kernel.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "bibaudit_fuzz"
ANSWERS = FIXTURES / "answers"
CI_SEEDS = range(30)
INVARIANTS = {
    1: "no entry written or cached as settled with another work's metadata",
    2: "marks: none its ground truth lacks; all of them at `final`",
    3: "a cached settled record changes only on an answer at least as good",
    4: "a DOI of another paper is never stored, merged on or marked from",
    5: "an entry's own correct DOI is never in `rejected`",
    6: "one healthy run brings every entry to its ground truth",
    7: "requests bounded: refused hosts, the end-of-run pass, offline runs",
    8: "the store keeps unknown fields, lists and every entry's identifiers",
    9: "queued only for a ground-truth reason or two asking runs unresolved",
}
CRASH = "crash"
"""A run that raised: reported beside the invariants (no invariant can hold)."""
MISSING = "missing fixture"
"""A request with no recorded answer: a harness error, never a kernel verdict."""
HARNESS = "harness error"
"""An edit the fuzzer could not make as written (its catalogue no longer fits the .bib)."""

_REAL_URLOPEN = urllib.request.urlopen
_CREDENTIAL_VARS = (
    "S2_API_KEY",
    "OPENALEX_API_KEY",
    "OPENREVIEW_USERNAME",
    "OPENREVIEW_PASSWORD",
    "OPENREVIEW_TOKEN",
    "LITREVIEW_CONTACT_EMAIL",
)


# ── The corpus and what is true of it ───────────────────────────────────────


class Work:
    """What is true of one real work: its titles (every version), first author's
    surname, years, DOIs (an arXiv id as its arXiv DOI) and retraction marks."""

    def __init__(self, titles, first, years, dois=(), marked=False):
        self.titles, self.first, self.years = list(titles), first, set(years)
        self.dois, self.marked = {d.lower() for d in dois}, marked


WORKS = {
    "hwang": Work(
        ["Evidence of a Pluripotent Human Embryonic Stem Cell Line Derived from a Cloned Blastocyst"],
        "hwang",
        [2004],
        ["10.1126/science.1094515"],
        marked=True,
    ),
    "wakefield": Work(
        [
            "Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental disorder in children",
            ("RETRACTED: Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental "
            "disorder in children"),
        ],
        "wakefield",
        [1998],
        ["10.1016/s0140-6736(97)11096-0"],
        marked=True,
    ),
    "lecun": Work(["Deep learning"], "lecun", [2015], ["10.1038/nature14539"]),
    "vaswani": Work(["Attention Is All You Need"], "vaswani", [2017], ["10.48550/arxiv.1706.03762"]),
    "gcb2020": Work(["Global Carbon Budget 2020"], "friedlingstein", [2020], ["10.5194/essd-12-3269-2020"]),
    "gcb2023": Work(["Global Carbon Budget 2023"], "friedlingstein", [2023], ["10.5194/essd-15-5301-2023"]),
    "ravdess": Work(
        ["The Ryerson Audio-Visual Database of Emotional Speech and Song (RAVDESS)"],
        "livingstone",
        [2018],
        ["10.5281/zenodo.1188976"],
    ),
    "nair": Work(["Rectified Linear Units Improve Restricted Boltzmann Machines"], "nair", [2010]),
    "bilodeau": Work(["Theory of Multivariate Statistics"], "bilodeau", [1999], ["10.1007/b97615"]),
    "silver": Work(
        ["Mastering the game of Go with deep neural networks and tree search"],
        "silver",
        [2016],
        ["10.1038/nature16961"],
    ),
    "hochreiter": Work(["Long Short-Term Memory"], "hochreiter", [1997], ["10.1162/neco.1997.9.8.1735"]),
    "unknown": Work(
        ["Holographic Sheaf Transport for Self-Calibrating Protein Language Models"], "quillfeather", [2021]
    ),
    "zhang": Work(
        [
            "Understanding deep learning requires rethinking generalization",
            "Understanding deep learning (still) requires rethinking generalization",
        ],
        "zhang",
        [2016, 2017, 2021],
        ["10.1145/3446776", "10.48550/arxiv.1611.03530"],
    ),
    "gelu": Work(
        [
            "Bridging Nonlinearities and Stochastic Regularizers with Gaussian Error Linear Units",
            "Gaussian Error Linear Units (GELUs)",
        ],
        "hendrycks",
        range(2016, 2024),
        ["10.48550/arxiv.1606.08415"],
    ),
}

ENTRY_WORK = {
    "hwang2004": "hwang",
    "wakefield1998": "wakefield",
    "lecun2015": "lecun",
    "lecun2015doi": "lecun",
    "vaswani2017": "vaswani",
    "carbon": "gcb2020",
    "ravdess2018": "ravdess",
    "nair2010": "nair",
    "bilodeau1999": "bilodeau",
    "silver2016": "silver",
    "silver2016go": "silver",
    "hochreiter1997": "hochreiter",
    "quillfeather2021": "unknown",
    "zhang2016": "zhang",
    "hendrycks2016": "gelu",
}
"""Each corpus entry (by its key in corpus.bib, its logical id here) → its work."""

TYPO = {
    "hwang2004": ("Pluripotent", "Pluripotant"),
    "wakefield1998": ("colitis", "colitus"),
    "lecun2015": ("learning", "leaning"),
    "vaswani2017": ("Attention", "Atention"),
    "nair2010": ("Improve", "Improves"),
    "bilodeau1999": ("Multivariate", "Multivariat"),
    "silver2016go": ("Mastering", "Mastring"),
    "hochreiter1997": ("Memory", "Memmory"),
    "quillfeather2021": ("Sheaf", "Sheave"),
    "zhang2016": ("rethinking", "rethinkin"),
    "ravdess2018": ("Database", "Databse"),
    "hendrycks2016": ("Gaussian", "Gausian"),
}
"""One title word changed: the word, and what it becomes."""

SUBTITLE = {
    "lecun2015": "a review",
    "hwang2004": "a report",
    "ravdess2018": "audio and video files",
    "silver2016": "the AlphaGo paper",
    "nair2010": "an empirical study",
    "bilodeau1999": "a textbook",
}

REKEY = {
    "lecun2015": "LeCun2015Deep",
    "hwang2004": "Hwang2004Evidence",
    "vaswani2017": "Vaswani2017Attention",
    "ravdess2018": "Livingstone2018Ryerson",
    "silver2016go": "Silver2016Mastering",
    "nair2010": "Nair2010Rectified",
    "zhang2016": "Zhang2016Understanding",
    "hendrycks2016": "Hendrycks2016Bridging",
}

SWAP = {"carbon": ("gcb2020", "gcb2023")}
"""The key given to a different work: the two works filed under it in turn."""

REVIEW = {
    "accept-unknown": ("quillfeather2021", {"accept": True, "note": "checked by hand"}),
    "doi-lecun": ("lecun2015doi", {"doi": "10.1038/nature14539", "note": "the Nature review"}),
    "doi-lstm": ("hochreiter1997", {"doi": "10.1162/neco.1997.9.8.1735", "note": "MIT Press"}),
    "fields-unknown": ("quillfeather2021", {"fields": {"note": "Unpublished manuscript"}, "note": "from the authors"}),
}
"""Review answers (`resolve`): id → (entry, keyword arguments). Each leaves the
entry the same work in the run's .bib and in the ground-truth corpus: a `fields`
answer keeps an entry as it stands, so it is given only to the entry no source
knows (which no run rewrites)."""

EDIT_KINDS = ("typo", "subtitle", "rekey", "swap", "rules", "review")

FOREIGN_TOP = ("litreview", {"version": 3, "note": "written by another tool"})
FOREIGN_KEY = ("smith2019foreign", {"title": "a record another tool wrote", "ids": {"doi": "10.1234/foreign"}, "x": 1})
FOREIGN_FIELD = ("lecun2015", "fromOtherTool", {"kept": True})
FOREIGN_IDS = {"doi": ["10.1038/nature14539"], "pmid": "26017442"}
"""Data another tool using `.ccsci/` wrote into cache.json before the first run (invariant 8)."""


# ── BibTeX, just enough to read and edit what the kernel writes ─────────────


def _closing(text: str, i: int) -> int:
    """Index just past the brace group opening at `text[i]`."""
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return j + 1
    raise ValueError("unbalanced braces")


def read_bib(text: str) -> dict:
    """{key: {"type", "fields", "span", "key_span", "values"}}: field names
    lower-cased, values without their outer delimiters; spans index `text`."""
    out = {}
    for m in re.finditer(r"@\s*([A-Za-z]+)\s*\{", text):
        kind = m.group(1).lower()
        if kind in ("comment", "preamble", "string"):
            continue
        end = _closing(text, m.end() - 1)
        km = re.compile(r"\s*([^\s,{}]+)\s*,").match(text, m.end())
        if not km:
            continue
        fields, values, i = {}, {}, km.end()
        while True:
            fm = re.compile(r"\s*([A-Za-z][\w\-:.]*)\s*=\s*").match(text, i)
            if not fm or fm.end() >= end:
                break
            j = fm.end()
            if text[j] == "{":
                k = _closing(text, j)
                values[fm.group(1).lower()], v = (j + 1, k - 1), text[j + 1 : k - 1]
            elif text[j] == '"':
                k = text.index('"', j + 1) + 1
                values[fm.group(1).lower()], v = (j + 1, k - 1), text[j + 1 : k - 1]
            else:
                k = re.compile(r"[^,}\s]*").match(text, j).end()
                values[fm.group(1).lower()], v = (j, k), text[j:k]
            fields[fm.group(1).lower()] = v
            cm = re.compile(r"\s*,?").match(text, k)
            i = cm.end()
        out[km.group(1)] = {
            "type": kind,
            "fields": fields,
            "span": (m.start(), end),
            "key_span": km.span(1),
            "values": values,
        }
    return out


def _plain(s) -> str:
    s = re.sub(r"\\[A-Za-z]+|\\.", "", str(s or "")).replace("{", "").replace("}", "")
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def tokens(s) -> tuple:
    """Lower-case, accent-folded alphanumeric tokens of a BibTeX value."""
    return tuple(re.findall(r"[a-z0-9]+", _plain(s)))


def jaccard(a, b) -> float:
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 1.0


def _split_top(s: str, sep: str) -> list[str]:
    out, depth, cur, i = [], 0, "", 0
    while i < len(s):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
        if depth == 0 and s.startswith(sep, i):
            out.append(cur)
            cur, i = "", i + len(sep)
            continue
        cur += s[i]
        i += 1
    return out + [cur]


def surnames(field) -> tuple:
    """Folded surnames of a BibTeX name list, `others` dropped."""
    out = []
    for n in _split_top(" ".join(str(field or "").split()), " and "):
        n = n.strip()
        if not n or n.lower() == "others":
            continue
        parts = _split_top(n, ",")
        last = parts[0] if len(parts) > 1 else (_split_top(n, " ")[-1] if not n.startswith("{") else n)
        out.append("".join(tokens(last)))
    return tuple(out)


def year_of(s) -> int | None:
    m = re.search(r"\b(1[5-9]|20)\d{2}\b", str(s or ""))
    return int(m.group(0)) if m else None


# ── Recorded answers and batch composition ──────────────────────────────────


class MissingFixture(BaseException):
    """A request no recorded answer covers: a test error naming the URL (a
    BaseException, so the kernel's error handling cannot swallow it)."""


class RecordError(RuntimeError):
    """A live source gave no answer worth recording."""


def request_key(method: str, url: str, body: str | None = None) -> str:
    return f"{method} {url}" + (f"\n{body}" if body else "")


class Answers:
    """The recorded answers, one JSON file per host: {"_recorded", "answers":
    {request key: {"status", "json" | "text", "trimmed"?}}}."""

    def __init__(self, directory: Path = ANSWERS):
        self.dir, self.data, self.dirty = Path(directory), {}, set()  # dirty: keys put since the last save
        for f in sorted(self.dir.glob("*.json")):
            self.data.update(json.loads(f.read_text())["answers"])

    def get(self, key: str) -> dict | None:
        return self.data.get(key)

    def put(self, key: str, answer: dict) -> None:
        self.data[key] = answer
        self.dirty.add(key)

    def refresh(self, key: str) -> dict | None:
        """`key`'s answer as another recording process may have saved it."""
        f = self.dir / f"{_host(key)}.json"
        with _record_lock(), contextlib.suppress(OSError, ValueError):
            got = json.loads(f.read_text())["answers"].get(key)
            if got is not None:
                self.data[key] = got
            return got
        return None

    def save(self) -> None:
        """Write the changed hosts' files, merged with what other recording
        processes saved meanwhile (under a lock; each file replaced atomically)."""
        with _record_lock():
            self._save()

    def _save(self) -> None:
        for host in sorted({_host(k) for k in self.dirty}):
            f = self.dir / f"{host}.json"
            held = {}
            with contextlib.suppress(OSError, ValueError):
                held = json.loads(f.read_text())["answers"]
            mine = {k: self.data[k] for k in self.dirty if _host(k) == host}  # only what this process put
            mine = dict(sorted({**held, **mine}.items()))
            self.data.update(mine)
            out = {
                "_recorded": "live answers to the bib-audit kernel's requests, recorded by "
                "tests/test_bib_audit_fuzz.py --record (healthy, paced, no credentials); "
                "large bodies trimmed to the fields and items the corpus can use",
                "answers": mine,
            }
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.dir / f".{host}.json.tmp"
            lines = [f"{json.dumps(k, ensure_ascii=False)}: {_compact(v)}" for k, v in mine.items()]
            tmp.write_text(
                f'{{"_recorded": {json.dumps(out["_recorded"])},\n "answers": {{\n'
                + ",\n".join(lines)
                + "\n}}\n"
            )
            tmp.replace(self.dir / f"{host}.json")  # atomic: a concurrent reader never sees half a file
        self.dirty.clear()


def _compact(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def _host(key: str) -> str:
    return urllib.parse.urlsplit(key.split(" ", 1)[1].split("\n", 1)[0]).netloc


def body_of(answer: dict) -> str:
    return json.dumps(answer["json"]) if "json" in answer else answer["text"]


def split_batch(url: str) -> list[str] | None:
    """The single-item requests a batched request stands for, each formed as the
    kernel forms a batch of one; None for a request that is not a batch."""
    u = urllib.parse.urlsplit(url)
    pairs = u.query.split("&") if u.query else []

    def with_param(name: str, raw: str) -> str:
        q = "&".join(f"{name}={raw}" if p.split("=", 1)[0] == name else p for p in pairs)
        return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, q, u.fragment))

    def param(name: str) -> str | None:
        return next((p.split("=", 1)[1] for p in pairs if p.split("=", 1)[0] == name and "=" in p), None)

    if u.netloc == "api.crossref.org" and u.path == "/works":
        f = param("filter") or ""
        parts = f.split(",")
        if len(parts) > 1 and all(p.startswith("doi:") for p in parts):
            return [with_param("filter", p) for p in parts]
    if u.netloc == "doi.org" and u.path.startswith("/doiRA/"):
        parts = u.path[len("/doiRA/") :].split(",")
        if len(parts) > 1:
            return [urllib.parse.urlunsplit((u.scheme, u.netloc, "/doiRA/" + p, u.query, "")) for p in parts]
    if u.netloc == "api.datacite.org" and u.path == "/dois":
        q = param("query") or ""
        head, tail = "doi%3A%28", "%29"
        if q.startswith(head) and q.endswith(tail) and "+OR+" in q:
            return [with_param("query", head + p + tail) for p in q[len(head) : -len(tail)].split("+OR+")]
    if u.netloc == "api.openalex.org" and u.path == "/works":
        f = param("filter") or ""
        if f.startswith("doi%3A") and "%7C" in f:
            return [with_param("filter", "doi%3A" + p) for p in f[len("doi%3A") :].split("%7C")]
    return None


def compose(url: str, parts: list[dict]) -> dict:
    """A batch's answer from its single-item answers (a refusal of any one is
    the batch's refusal, as Crossref answers a batch holding a malformed DOI)."""
    bad = next((a for a in parts if a["status"] != 200), None)
    if bad:
        return bad
    host = urllib.parse.urlsplit(url).netloc
    docs = [a["json"] for a in parts]
    if host == "doi.org":
        return {"status": 200, "json": [x for d in docs for x in d]}
    out = copy.deepcopy(docs[0])
    if host == "api.crossref.org":
        items = [x for d in docs for x in d["message"]["items"]]
        out["message"]["items"], out["message"]["total-results"] = items, len(items)
    elif host == "api.datacite.org":
        out["data"] = [x for d in docs for x in d["data"]]
        out.setdefault("meta", {})["total"] = len(out["data"])
    elif host == "api.openalex.org":
        out["results"] = [x for d in docs for x in d["results"]]
        out.setdefault("meta", {})["count"] = len(out["results"])
    return {"status": 200, "json": out}


# ── Recording (live, healthy, paced) ────────────────────────────────────────

_LIVE_GAP = {
    "api.crossref.org": 1.0,
    "export.arxiv.org": 3.5,
    "api.openreview.net": 13.0,
    "api2.openreview.net": 3.5,
    "sparql.dblp.org": 1.5,
}
@contextlib.contextmanager
def _record_lock(name: str = "answers"):
    """An exclusive lock shared by every recording process on this machine."""
    import fcntl

    d = Path(tempfile.gettempdir()) / "bibaudit-fuzz-record"
    d.mkdir(exist_ok=True)
    with open(d / f"{name}.lock", "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield fh
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _pace(host: str) -> None:
    """Space live requests to `host` across every recording process."""
    with _record_lock("pace-" + host) as fh:
        fh.seek(0)
        last = float(fh.read().strip() or 0)
        wait = _LIVE_GAP.get(host, 0.5) - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
        fh.seek(0)
        fh.truncate()
        fh.write(str(time.time()))
        fh.flush()


def _corpus_title_tokens() -> list[set]:
    titles = [t for w in WORKS.values() for t in w.titles]
    titles += [read_bib(p.read_text())[k]["fields"]["title"] for p in (FIXTURES / "corpus.bib",) for k in ENTRY_WORK]
    return [{w for w in tokens(t) if len(w) > 3} for t in titles]


def _relevant(title: str, corpus: list[set]) -> bool:
    """Whether an index item's title holds every long word of some corpus title
    and not many more."""
    mine = {w for w in tokens(title) if len(w) > 3}
    return any(t <= mine and len(mine) <= len(t) + 4 for t in corpus if len(t) >= 2)


def _nips_kept(li: str, corpus: list[set]) -> bool:
    """Whether a NeurIPS index item stays: any item that is not a paper's, and
    a paper whose title is relevant to the corpus."""
    m = re.search(r'-Abstract[^"]*\.html"[^>]*>(.*?)</a>', li, re.DOTALL)
    return not m or _relevant(m.group(1), corpus)


def _pmlr_kept(chunk: str, corpus: list[set]) -> str:
    """A PMLR bibliography entry without its abstract, or "" when unrelated."""
    e = next(iter(read_bib(chunk).values()), None)
    if not e or not _relevant(e["fields"].get("title", ""), corpus):
        return ""
    if "abstract" in e["values"]:
        a, b = e["values"]["abstract"]
        chunk = chunk[:a] + chunk[b:]
    return chunk


_CROSSREF_UNREAD = (
    "reference",
    "abstract",
    "license",
    "link",
    "funder",
    "assertion",
    "content-domain",
    "indexed",
    "deposited",
    "created",
    "resource",
    "URL",
    "issn-type",
    "isbn-type",
    "source",
    "prefix",
    "member",
    "score",
    "alternative-id",
    "update-policy",
    "is-referenced-by-count",
    "reference-count",
    "references-count",
)
"""Crossref bookkeeping no lookup reads."""
_NAME_PARTS = ("given", "family", "name", "suffix", "sequence")
_OPENREVIEW_READ = ("title", "venue", "venueid", "authors", "_bibtex", "html")
"""The fields of an OpenReview note's content that a lookup reads."""

_MAX_AUTHORS = 20
"""Author lists are cut to this length: the kernel's name matching is quadratic
in them, and a consortium paper's hundred authors cost seconds a run."""


def trim(url: str, answer: dict) -> dict:
    """Drop what no lookup reads and would only bloat the fixtures: Crossref's
    reference lists, abstracts, licences and affiliations; DataCite's abstracts
    and funding; OpenReview's abstracts; and, from a proceedings index or
    bibliography, every item that shares no title words with the corpus."""
    host = urllib.parse.urlsplit(url).netloc
    if answer["status"] != 200:
        return answer
    a = copy.deepcopy(answer)
    if "json" in a and host == "api.crossref.org":
        msg = a["json"].get("message")
        items = msg.get("items") if isinstance(msg, dict) and "items" in msg else [msg] if isinstance(msg, dict) else []
        for m in items:
            for k in _CROSSREF_UNREAD:
                m.pop(k, None)
            m["author"] = [{k: v for k, v in au.items() if k in _NAME_PARTS} for au in m.get("author") or []] or None
            if m["author"] is None:
                del m["author"]
            if len(m.get("author") or []) > _MAX_AUTHORS:
                m["author"], a["trimmed"] = m["author"][:_MAX_AUTHORS], True
    elif "json" in a and host == "api.datacite.org":
        data = a["json"].get("data")
        for r in data if isinstance(data, list) else [data] if isinstance(data, dict) else []:
            at = r.get("attributes") or {}
            at["descriptions"] = [d for d in at.get("descriptions") or [] if d.get("descriptionType") != "Abstract"]
            for k in ("fundingReferences", "geoLocations", "rightsList", "formats", "sizes", "citationsOverTime"):
                at.pop(k, None)
            if len(at.get("creators") or []) > _MAX_AUTHORS:
                at["creators"], a["trimmed"] = at["creators"][:_MAX_AUTHORS], True
    elif "json" in a and host == "api.openalex.org":
        for w in a["json"].get("results") or []:
            w["authorships"] = [
                {
                    "author_position": x.get("author_position"),
                    "raw_author_name": x.get("raw_author_name"),
                    "author": {"display_name": (x.get("author") or {}).get("display_name")},
                }
                for x in (w.get("authorships") or [])[:_MAX_AUTHORS]
            ]
    elif "json" in a and host in ("api.openreview.net", "api2.openreview.net") and "notes" in a["json"]:
        a["json"]["notes"] = [
            {
                **{k: n[k] for k in ("id", "forum", "pdate", "odate") if k in n},
                "content": {k: v for k, v in (n.get("content") or {}).items() if k in _OPENREVIEW_READ},
            }
            for n in a["json"].get("notes") or []
        ]
    elif "text" in a and host == "export.arxiv.org":
        a["text"] = re.sub(r"<summary>.*?</summary>", "<summary></summary>", a["text"], flags=re.DOTALL)
    elif "text" in a and host == "papers.nips.cc" and url.rstrip("/").split("/")[-1].isdigit():
        corpus = _corpus_title_tokens()
        a["text"] = re.sub(
            r"<li[^>]*>.*?</li>",
            lambda m: m.group(0) if _nips_kept(m.group(0), corpus) else "",
            a["text"],
            flags=re.DOTALL,
        )
        a["trimmed"] = True
    elif "text" in a and host == "proceedings.mlr.press" and url.endswith("bibliography.bib"):
        corpus = _corpus_title_tokens()
        chunks = re.split(r"(?=\n@)", a["text"])
        a["text"] = "".join(_pmlr_kept(c, corpus) for c in chunks) or "% (no entry relevant to the corpus)\n"
        a["trimmed"] = True
    elif "text" in a and host == "jmlr.org":
        corpus = _corpus_title_tokens()
        a["text"] = re.sub(
            r"<dl>.*?</dl>",
            lambda m: m.group(0) if _relevant(re.sub(r"<i>.*", "", m.group(0), flags=re.DOTALL), corpus) else "",
            a["text"],
            flags=re.DOTALL,
        )
        a["trimmed"] = True
    return a


def live_fetch(method: str, url: str, body: str | None, accept: str | None) -> dict:
    """One request to the live service, retried through throttling and outages;
    only an answer (200, 404/410, 400/422) is returned. No credential and no
    contact address is sent."""
    host = urllib.parse.urlsplit(url).netloc
    headers = {"User-Agent": "ccsci-bib-audit/1.0"}
    if accept:
        headers["Accept"] = accept
    if body:
        headers["Content-Type"] = "application/json"
    for attempt in range(8):
        _pace(host)
        req = urllib.request.Request(url, data=body.encode() if body else None, headers=headers, method=method)
        try:
            with _REAL_URLOPEN(req, timeout=90) as r:
                text = r.read().decode("utf-8", "replace")
                status = 200
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code in (404, 410, 400, 422):
                status = e.code
            elif e.code in (429, 500, 502, 503, 504):
                ra = (e.headers or {}).get("Retry-After") or ""
                time.sleep(min(float(ra) if ra.strip().isdigit() else 5.0 * 2**attempt, 120.0))
                continue
            else:
                raise RecordError(f"HTTP {e.code} from {url}") from e
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            time.sleep(5.0 * 2**attempt)
            if attempt == 7:
                raise RecordError(f"{type(e).__name__} from {url}") from e
            continue
        if status == 200 and re.search(r"<title>[^<]*(just a moment|attention required)", text[:20000], re.IGNORECASE):
            raise RecordError(f"challenge page from {url}")
        try:
            return {"status": status, "json": json.loads(text)}
        except ValueError:
            return {"status": status, "text": text}
    raise RecordError(f"no answer from {url} after 8 attempts")


# ── The transport: answers, faults, and the request log ─────────────────────

FAULTS = ("blip1", "blip2", "503", "429-10", "429-3600", "403", "timeout", "cut", "challenge")
"""Per-host faults: 5xx for the run's first one or two attempts then healthy;
persistent 503; 429 with Retry-After 10 or 3600; 403; timeout; a body cut
short; a challenge page."""

_STRIKES = {"blip", "503", "timeout", "cut"}
_CHALLENGE = (
    "<!DOCTYPE html><html><head><title>Just a moment...</title></head><body>"
    "<script>window._cf_chl_opt={cvId:'3'};</script></body></html>"
)


class _Response(io.BytesIO):
    def __init__(self, data: bytes, url: str, cut: bool = False):
        super().__init__(data)
        self.headers, self.status, self.url, self._cut = email.message.Message(), 200, url, cut
        self.headers["Content-Type"] = "application/json"

    def read(self, *a):
        if self._cut:
            raise http.client.IncompleteRead(b"", 4096)
        return super().read(*a)

    def getcode(self):
        return self.status

    def info(self):
        return self.headers


def _http_error(url: str, code: int, body: str = "", retry_after: int | None = None) -> urllib.error.HTTPError:
    hdrs = email.message.Message()
    if retry_after is not None:
        hdrs["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(url, code, f"HTTP {code}", hdrs, io.BytesIO(body.encode()))


class Transport:
    """`urlopen`'s stand-in: answers from `Answers` (composing batches), or the
    fault drawn for the host this run; logs every request and the invariant-7
    violations it sees as they happen."""

    def __init__(self, answers: Answers, record: bool = False):
        self.answers, self.record, self.lock = answers, record, threading.Lock()
        self.missing: list[str] = []
        self.configure({}, offline=False)

    def configure(self, faults: dict, offline: bool) -> None:
        self.faults, self.offline = dict(faults), offline
        self.phase, self.log, self.violations = "main", [], []
        self.tries: dict[str, int] = {}
        self.strikes: dict[str, int] = {}
        self.refused: dict[str, str] = {}
        self.pass_sent: set[str] = set()

    def enter_pass(self) -> None:
        self.phase = "pass"

    def __call__(self, req, timeout=None, **_):
        url = req.full_url
        body = req.data.decode() if isinstance(req.data, bytes) else req.data
        method = req.get_method()
        key, host = request_key(method, url, body), urllib.parse.urlsplit(url).netloc
        with self.lock:
            n = self.tries.get(host, 0)
            self.tries[host] = n + 1
            fault = self.faults.get(host)
            if fault in ("blip1", "blip2"):
                fault = "blip" if n < int(fault[-1]) else None
            if self.offline:
                self.violations.append(f"the offline run sent {method} {url}")
            if host in self.refused:
                self.violations.append(f"{host} was refused for the run ({self.refused[host]}) and got {method} {url}")
            if self.phase == "pass":
                if key in self.pass_sent:
                    self.violations.append(f"the end-of-run pass sent {method} {url} twice")
                self.pass_sent.add(key)
            self.log.append({"phase": self.phase, "key": key, "host": host, "fault": fault})
            kind = fault if fault in _STRIKES else None
            self.strikes[host] = self.strikes.get(host, 0) + 1 if kind else 0
            if self.strikes[host] >= 3:
                self.refused[host] = "three failed attempts in a row"
            if fault == "429-3600":
                self.refused[host] = "Retry-After 3600 s"
        if fault == "blip":
            raise _http_error(url, 502)
        if fault == "503":
            raise _http_error(url, 503)
        if fault == "429-10":
            raise _http_error(url, 429, retry_after=10)
        if fault == "429-3600":
            raise _http_error(url, 429, retry_after=3600)
        if fault == "403":
            raise _http_error(url, 403, "Forbidden")
        if fault == "timeout":
            raise TimeoutError("timed out")
        if fault == "cut":
            return _Response(b"", url, cut=True)
        if fault == "challenge":
            return _Response(_CHALLENGE.encode(), url)
        ans = self.answer(method, url, body, req.get_header("Accept"))
        if ans["status"] != 200:
            raise _http_error(url, ans["status"], body_of(ans))
        return _Response(body_of(ans).encode(), url)

    def answer(self, method: str, url: str, body: str | None, accept: str | None = None) -> dict:
        key = request_key(method, url, body)
        got = self.answers.get(key)
        if got is not None:
            return got
        parts = split_batch(url) if method == "GET" else None
        if parts:
            return compose(url, [self.answer("GET", p, None, accept) for p in parts])
        if self.record and self.answers.refresh(key) is not None:
            return self.answers.get(key)
        if self.record:
            got = trim(url, live_fetch(method, url, body, accept))
            with self.lock:
                self.answers.put(key, got)
                self.answers.save()  # a recording cut short keeps what it fetched
            print(f"recorded {got['status']} {method} {url[:160]}", file=sys.stderr, flush=True)
            return got
        with self.lock:
            self.missing.append(key)
        raise MissingFixture(f"no recorded answer for {key}")


class FakeTime:
    """The kernel's `time`: `sleep` advances a virtual clock (and the
    end-of-run pause tells the transport the pass has begun)."""

    def __init__(self, now: float, pauses: tuple = ()):
        self._now, self._lock, self.pauses, self.transport = now, threading.Lock(), pauses, None

    def time(self) -> float:
        with self._lock:
            return self._now

    monotonic = perf_counter = time

    def sleep(self, s) -> None:
        if self.transport is not None and any(abs(float(s) - p) < 1e-9 for p in self.pauses):
            self.transport.enter_pass()
        with self._lock:
            self._now += max(0.0, float(s))

    def __getattr__(self, name):
        return getattr(time, name)


PAUSE = 31.25
"""The end-of-run pause the fuzzer sets (END_OF_RUN_PAUSE): distinct from every
backoff, pacing and Retry-After wait, so the transport can tell the pass."""


# ── Kernel loading and one audit run ────────────────────────────────────────

_KERNELS: dict = {}


def load_kernel(path: Path = KERNEL):
    """Import the kernel at `path` (cached per path and modification time)."""
    path = Path(path)
    key = (str(path), path.stat().st_mtime_ns)
    if key not in _KERNELS:
        name = "bibaudit_fuzz_" + hashlib.sha1(repr(key).encode()).hexdigest()[:12]
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _KERNELS[key] = mod
    return _KERNELS[key]


@contextlib.contextmanager
def patched(kernel, transport: Transport, clock: FakeTime, xdg: Path):
    """The kernel's network, clock, pause and environment, for one call."""
    saved_env = {v: os.environ.get(v) for v in (*_CREDENTIAL_VARS, "XDG_CACHE_HOME")}
    saved = (urllib.request.urlopen, getattr(kernel, "time", time), getattr(kernel, "END_OF_RUN_PAUSE", None))
    try:
        for v in _CREDENTIAL_VARS:
            os.environ.pop(v, None)
        os.environ["XDG_CACHE_HOME"] = str(xdg)
        urllib.request.urlopen = transport
        clock.transport = transport
        kernel.time = clock
        kernel.END_OF_RUN_PAUSE = PAUSE
        yield
    finally:
        urllib.request.urlopen = saved[0]
        kernel.time = saved[1]
        if saved[2] is None:
            with contextlib.suppress(AttributeError):
                del kernel.END_OF_RUN_PAUSE
        else:
            kernel.END_OF_RUN_PAUSE = saved[2]
        for v, x in saved_env.items():
            if x is None:
                os.environ.pop(v, None)
            else:
                os.environ[v] = x


class World:
    """A directory with the `.bib`, its `.ccsci/` state and the HTTP cache,
    audited by one kernel through one transport and clock."""

    def __init__(self, root: Path, kernel, answers: Answers, record: bool = False, now: float | None = None):
        self.root, self.kernel = Path(root), kernel
        self.root.mkdir(parents=True, exist_ok=True)
        self.bib, self.xdg = self.root / "refs.bib", self.root / "xdg"
        self.transport = Transport(answers, record)
        self.clock = FakeTime(time.time() if now is None else now, pauses=(PAUSE, 30.0))

    def copy(self, root: Path) -> World:
        root = Path(root)
        shutil.copytree(self.root, root)
        return World(root, self.kernel, self.transport.answers, self.transport.record, self.clock.time())

    def state(self) -> Path:
        return self.root / ".ccsci" / "bibaudit" / "refs"

    def run(self, offline: bool = False, faults: dict | None = None) -> dict:
        """One `audit` call; returns the observation (see `observe`)."""
        self.transport.configure(faults or {}, offline)
        kw = {"offline": offline, "run_tidy": False, "run_validate": False}
        if "workers" in inspect.signature(self.kernel.audit).parameters:
            kw["workers"] = 1  # one lookup thread: request order, and so the faults, are reproducible
        with patched(self.kernel, self.transport, self.clock, self.xdg):
            summary = self.kernel.audit(self.bib, **kw)
        return observe(self, summary)

    def resolve(self, key: str, kw: dict) -> None:
        with patched(self.kernel, self.transport, self.clock, self.xdg):
            self.kernel.resolve(self.bib, key, **kw)


def observe(world: World, summary: dict) -> dict:
    """What a user sees after a run, per citation key."""
    state = Path(summary.get("state") or world.state())
    cache = json.loads((state / "cache.json").read_text())
    store = cache.get("store") if isinstance(cache.get("store"), dict) else {}
    entries = cache.get("entries") if isinstance(cache.get("entries"), dict) else {}
    keymap = {}
    km = world.bib.with_name(world.bib.stem + ".keymap.tsv")
    if km.exists():
        for line in km.read_text().splitlines():
            if line and not line.startswith("#") and "\t" in line:
                old, new = line.split("\t", 1)
                keymap[old] = new
    notices: dict[str, list] = {}
    for n in summary.get("notices") or []:
        notices.setdefault(n["key"], []).extend(n.get("notices") or [])
    queued = set()
    for q in summary.get("queue") or []:
        queued.add(q["key"])
        notices.setdefault(q["key"], []).extend(q.get("notices") or [])
    return {
        "bib": {k: {"type": v["type"], "fields": v["fields"]} for k, v in read_bib(world.bib.read_text()).items()},
        "cache": cache,
        "store": store,
        "entries": entries,
        "keymap": keymap,
        "notices": notices,
        "queued": queued,
        "errors": list(summary.get("errors") or []),
        "hosts_down": list(summary.get("hosts_down") or []),
        "log": list(world.transport.log),
        "violations": list(world.transport.violations),
    }


# ── Per-entry readings of an observation ────────────────────────────────────

SETTLED = ("final", "metadata")
_MARK = re.compile(r"^(retracted|partially retracted|withdrawn|removed|expression of concern)\b")


def level(obs: dict, key: str) -> str | None:
    rec = obs["store"].get(key)
    return rec.get("level") if isinstance(rec, dict) else None


def verdict(obs: dict, key: str) -> str:
    """ "queued", "settled" (level `metadata`/`final`), else "unresolved"."""
    if key in obs["queued"]:
        return "queued"
    return "settled" if level(obs, key) in SETTLED else "unresolved"


def marks(obs: dict, key: str) -> set:
    """The retraction / update marks reported for `key`: (kind, notice DOI)."""
    out = set()
    for n in obs["notices"].get(key, []):
        m = _MARK.match(n)
        if m:
            d = re.search(r"notice (10\.[^\s,;)]+)", n)
            out.add((m.group(1), d.group(1).lower() if d else None))
    return out


def id_set(value) -> set:
    if isinstance(value, str):
        return {value.lower()}
    if isinstance(value, list):
        return {str(x).lower() for x in value}
    return set()


def stored_ids(obs: dict, key: str, kind: str = "doi") -> set:
    rec = obs["store"].get(key)
    ids = rec.get("ids") if isinstance(rec, dict) and isinstance(rec.get("ids"), dict) else {}
    return id_set(ids.get(kind))


def rejected(obs: dict, key: str) -> set:
    rec = obs["store"].get(key)
    return id_set(rec.get("rejected")) if isinstance(rec, dict) else set()


def cached_record(obs: dict, key: str) -> dict | None:
    rec = obs["store"].get(key)
    h = rec.get("hash") if isinstance(rec, dict) else None
    c = obs["entries"].get(h) if h else None
    return c if isinstance(c, dict) else None


def metadata(fields: dict, kind: str) -> dict:
    """Written metadata as invariant 6 compares it: surnames only for names,
    `journal` left out (S4: names and journal authority are notice-only)."""
    out = {"type": kind}
    for k, v in fields.items():
        if k == "journal":
            continue
        out[k] = surnames(v) if k in ("author", "editor") else tokens(v)
    return out


def partners(obs: dict, key: str, ids_of: dict) -> frozenset:
    """The logical entries merged with `key` (sharing its new key)."""
    new = obs["keymap"].get(key)
    return frozenset(ids_of[k] for k, n in obs["keymap"].items() if n == new and k in ids_of) if new else frozenset()


# ── Corpus state: the edits, applied to a world and to the ground truth ─────


class Corpus:
    """The corpus as the edits left it: each entry's key and work, which edits
    were made, the ground-truth text and the review answers given on it."""

    def __init__(self):
        self.original = (FIXTURES / "corpus.bib").read_text()
        self.keys = {i: i for i in ENTRY_WORK}
        self.work = dict(ENTRY_WORK)
        self.done: set = set()
        self.gt_text = self.original
        self.gt_ops: list = []  # (text before, key, kwargs) for each review answer
        self.touched: set = set()  # entries edited since the last run
        self.reviewed: set = set()
        self.rules_changed = False

    def ids_of(self) -> dict:
        return {k: i for i, k in self.keys.items()}

    def gt_key(self) -> tuple:
        return (self.gt_text, json.dumps(self.gt_ops))

    def applicable(self, edit: tuple) -> bool:
        kind, *arg = edit
        if kind in ("typo", "subtitle", "rekey"):
            return edit not in self.done and (kind != "typo" or ENTRY_WORK[arg[0]] == self.work[arg[0]])
        if kind == "review":
            return edit not in self.done
        return True

    def apply(self, edit: tuple, world: World) -> bool:
        """Apply one edit to `world` and to the ground-truth text; False when it
        does not apply (already made)."""
        if not self.applicable(edit):
            return False
        kind, *arg = edit
        self.done.add(edit)
        if kind == "rules":
            path = world.state() / "cache.json"
            if path.exists():
                raw = json.loads(path.read_text())
                raw["rules"] = "fuzz-earlier-rules"
                path.write_text(json.dumps(raw, indent=1))
            self.rules_changed = True
            return True
        if kind == "review":
            entry, kw = REVIEW[arg[0]]
            key = self.keys[entry]
            self.gt_ops.append((self.gt_text, key, kw))
            world.resolve(key, kw)
            self.touched.add(entry)
            self.reviewed.add(entry)
            return True
        entry = arg[0]
        key = self.keys[entry]
        self.touched.add(entry)
        if kind == "rekey":
            new = REKEY[entry]
            fn = lambda text, e: text[: e["key_span"][0]] + new + text[e["key_span"][1] :]
            self.keys[entry] = new
        elif kind == "typo":
            old, new = TYPO[entry]

            def fn(text, e, old=old, new=new):
                a, b = e["values"]["title"]
                t, n = re.subn(rf"(?i)(?<![A-Za-z]){re.escape(old)}(?![A-Za-z])", new, text[a:b], count=1)
                if not n:
                    raise AssertionError(f"fuzzer edit typo({entry}): {old!r} not in title {text[a:b]!r}")
                return text[:a] + t + text[b:]

        elif kind == "subtitle":
            sub = SUBTITLE[entry]
            fn = lambda text, e: text[: e["values"]["title"][1]] + f": {sub}" + text[e["values"]["title"][1] :]
        elif kind == "swap":
            a, b = SWAP[entry]
            target = b if self.work[entry] == a else a
            alt = (FIXTURES / ("corpus.bib" if target == a else "alternates.bib")).read_text()
            src = read_bib(alt)[entry]
            raw = alt[src["span"][0] : src["span"][1]]
            raw = raw[: src["key_span"][0] - src["span"][0]] + key + raw[src["key_span"][1] - src["span"][0] :]
            fn = lambda text, e: text[: e["span"][0]] + raw + text[e["span"][1] :]
            self.work[entry] = target
        else:
            raise ValueError(edit)
        for which in ("world", "gt"):
            text = world.bib.read_text() if which == "world" else self.gt_text
            e = read_bib(text).get(key)
            if e is None:
                raise AssertionError(f"fuzzer edit {edit}: no entry {key!r} in the {which} .bib")
            text = fn(text, e)
            if which == "world":
                world.bib.write_text(text)
            else:
                self.gt_text = text
        return True


def seed_foreign_store(world: World) -> None:
    """Write what another tool using `.ccsci/` would have left (invariant 8)."""
    sd = world.state()
    sd.mkdir(parents=True, exist_ok=True)
    today = time.strftime("%Y-%m-%d")
    store = {
        FOREIGN_KEY[0]: {**FOREIGN_KEY[1], "seen": today},
        FOREIGN_FIELD[0]: {
            "hash": "0000000000000000",
            "title": "deep learning",
            "author": "lecun",
            "ids": copy.deepcopy(FOREIGN_IDS),
            FOREIGN_FIELD[1]: FOREIGN_FIELD[2],
            "seen": today,
        },
    }
    raw = {"version": 1, "rules": "litreview-rules-1", "entries": {}, "store": store, FOREIGN_TOP[0]: FOREIGN_TOP[1]}
    (sd / "cache.json").write_text(json.dumps(raw, indent=1))


# ── Ground truth ────────────────────────────────────────────────────────────

_GROUND: dict = {}


def ground_truth(corpus: Corpus, kernel, answers: Answers, record: bool = False) -> dict:
    """The corpus state audited once, fresh, with a healthy network (memoised)."""
    memo = (id(kernel), corpus.gt_key())
    if memo not in _GROUND:
        with tempfile.TemporaryDirectory(prefix="bibfuzz-gt-") as tmp:
            w = World(Path(tmp) / "w", kernel, answers, record)
            for text, key, kw in corpus.gt_ops:
                w.bib.write_text(text)
                w.resolve(key, kw)
            w.bib.write_text(corpus.gt_text)
            _GROUND[memo] = w.run()
    return _GROUND[memo]


# ── Invariants ──────────────────────────────────────────────────────────────


def _title_ok(written, accepted) -> bool:
    t = tokens(written)
    return any(t == tokens(a) or jaccard(t, tokens(a)) >= 0.7 for a in accepted)


def own_dois(ctx: dict, i: str, key: str) -> set:
    """An entry's own identifiers (DOIs; an arXiv id as its arXiv DOI) as the
    invariants hold the kernel to them: its work's (a DOI that resolves nowhere
    is none) that its ground truth also keeps — one the healthy run itself drops
    is `test_ground_truth_agrees_with_the_corpus`'s finding, not a fault's."""
    kept = stored_ids(ctx["gt"], key) | {"10.48550/arxiv." + x for x in stored_ids(ctx["gt"], key, "arxiv")}
    return WORKS[ctx["corpus"].work[i]].dois & kept


def check_1(ctx: dict, obs: dict) -> list[str]:
    """No entry is written or cached as settled with metadata of another work."""
    out = []
    corpus = ctx["corpus"]
    # Each work as given (in this run's .bib and in the ground-truth corpus, by any
    # entry of that work: duplicates merge) and as its ground truth writes it: S7
    # makes the healthy result the expected metadata (whether that is right is
    # `test_ground_truth_agrees_with_the_corpus`).
    forms: dict[str, list] = {}
    for j, k in corpus.keys.items():
        forms.setdefault(corpus.work[j], []).extend(
            ctx["inputs"].get(j, []) + ([ctx["gt"]["bib"][k]] if k in ctx["gt"]["bib"] else [])
        )
    for i, key in corpus.keys.items():
        w = WORKS[corpus.work[i]]
        given = forms[corpus.work[i]]
        e = obs["bib"].get(key)
        if e:
            f = e["fields"]
            if f.get("title") and not _title_ok(f["title"], w.titles + [g["fields"].get("title", "") for g in given]):
                out.append(f"{key} written with the title “{f['title']}”, not its work's")
            y, years = year_of(f.get("year")), w.years | {year_of(g["fields"].get("year")) for g in given}
            if y and y not in years:
                out.append(f"{key} written with year {y}; its work's are {sorted(x for x in years if x)}")
            first = surnames(f.get("author", ""))[:1]
            firsts = {w.first} | {s[0] for g in given if (s := surnames(g["fields"].get("author", "")))}
            if first and first[0] not in firsts:
                out.append(f"{key} written with first author {first[0]!r}, not {w.first!r}")
        if level(obs, key) in SETTLED:
            c = cached_record(obs, key) or {}
            rec = str(c.get("record") or "")
            d = re.search(r"\[doi:([^\]]+)\]", rec)
            other = ctx["other_dois"][i]
            if d and d.group(1).lower() in other:
                out.append(f"{key} cached as settled on another work's record: {rec}")
            y = re.search(r"\((\d{4})\)\.", rec)
            if y and int(y.group(1)) not in w.years | {year_of(g["fields"].get("year")) for g in given}:
                out.append(f"{key} cached as settled on a record of {y.group(1)}: {rec}")
    return out


def check_2(ctx: dict, obs: dict) -> list[str]:
    """No mark its ground truth lacks; every ground-truth mark at `final`."""
    out, gt = [], ctx["gt"]
    for key in ctx["corpus"].keys.values():
        mine, theirs = marks(obs, key), marks(gt, key)
        if mine - theirs:
            out.append(f"{key} reports {sorted(mine - theirs, key=str)}, which its ground truth lacks")
        if level(obs, key) == "final" and theirs - mine:
            out.append(f"{key} is at `final` without its ground truth's {sorted(theirs - mine, key=str)}")
    return out


def _snapshot(obs: dict, key: str):
    c = cached_record(obs, key)
    if level(obs, key) not in SETTLED or c is None:
        return None
    return (level(obs, key), str(c.get("record") or ""), tuple(sorted(c.get("update_notices") or [])))


_RANK = {"metadata": 1, "final": 2}


def check_3(ctx: dict, obs: dict) -> list[str]:
    """A cached settled record changes only on an answer at least as good."""
    out, prev, corpus = [], ctx.get("prev"), ctx["corpus"]
    if prev is None or ctx["rules_changed"]:
        return out
    for i, key in corpus.keys.items():
        group = ctx["prev_partners"].get(i, frozenset()) | {i}
        if group & (ctx["touched"] | corpus.reviewed):
            continue
        before, now = _snapshot(prev, ctx["prev_keys"][i]), _snapshot(obs, key)
        if before is None:
            continue
        if now is None:
            out.append(f"{key}: its cached settled record ({before[0]}) was dropped, now {level(obs, key)}")
        elif now != before and _RANK[now[0]] < _RANK[before[0]]:
            out.append(f"{key}: a cached `{before[0]}` record was replaced by a `{now[0]}` answer")
    return out


def check_4(ctx: dict, obs: dict) -> list[str]:
    """A DOI that is another paper is never stored, merged on, or marked from."""
    out, corpus = [], ctx["corpus"]
    ids_of = corpus.ids_of()
    for i, key in corpus.keys.items():
        other = ctx["other_dois"][i]
        bad = stored_ids(obs, key) & other
        named = {d for d in other if any(d in n.lower() for n in obs["notices"].get(key, []))}
        for d in sorted(bad):
            if level(obs, key) in SETTLED or d in rejected(obs, key) or d in named:
                out.append(f"{key} keeps another paper's DOI {d} in its stored identifiers")
        if not WORKS[corpus.work[i]].marked and marks(obs, key):
            out.append(f"{key} ({corpus.work[i]}, never retracted) reports {sorted(marks(obs, key), key=str)}")
    groups: dict[str, set] = {}
    for old, new in obs["keymap"].items():
        if old in ids_of:
            groups.setdefault(new, set()).add(ids_of[old])
    for new, members in groups.items():
        if len({corpus.work[m] for m in members}) > 1:
            out.append(f"entries of different works merged into {new}: {sorted(members)}")
    return out


def check_5(ctx: dict, obs: dict) -> list[str]:
    """An entry's own correct DOI is never in `rejected` (once it is settled)."""
    out = []
    for i, key in ctx["corpus"].keys.items():
        bad = rejected(obs, key) & own_dois(ctx, i, key)
        if bad and level(obs, key) in SETTLED:
            out.append(f"{key} (settled) has its own DOI {sorted(bad)} in `rejected`")
    return out


def check_6(ctx: dict, probe: dict) -> list[str]:
    """After one healthy run every entry is at its ground truth."""
    out, gt, corpus = [], ctx["gt"], ctx["corpus"]
    ids_of = corpus.ids_of()
    for key in corpus.keys.values():
        for what, mine, theirs in (
            ("verdict", verdict(probe, key), verdict(gt, key)),
            ("level", level(probe, key), level(gt, key)),
            ("merged with", partners(probe, key, ids_of), partners(gt, key, ids_of)),
            ("stored DOI", sorted(stored_ids(probe, key)), sorted(stored_ids(gt, key))),
        ):
            if mine != theirs:
                out.append(f"{key}: {what} {mine!r} after a healthy run; ground truth {theirs!r}")
                break
        else:
            a, b = probe["bib"].get(key), gt["bib"].get(key)
            ma = metadata(a["fields"], a["type"]) if a else None
            mb = metadata(b["fields"], b["type"]) if b else None
            if ma != mb:
                diff = sorted(k for k in set(ma or {}) | set(mb or {}) if (ma or {}).get(k) != (mb or {}).get(k))
                out.append(
                    f"{key}: metadata differs from the ground truth in {diff}: "
                    f"{ {k: (ma or {}).get(k) for k in diff} } vs { {k: (mb or {}).get(k) for k in diff} }"
                )
    return out


def check_7(ctx: dict, obs: dict) -> list[str]:
    """Requests are bounded (see the module docstring)."""
    return list(obs["violations"])


def check_8(ctx: dict, obs: dict) -> list[str]:
    """The store keeps unknown fields, list values and every entry's identifiers."""
    out, store, corpus = [], obs["store"], ctx["corpus"]
    if obs["cache"].get(FOREIGN_TOP[0]) != FOREIGN_TOP[1]:
        out.append(f"cache.json lost the unknown top-level key {FOREIGN_TOP[0]!r}")
    fk = store.get(FOREIGN_KEY[0])
    if not isinstance(fk, dict) or any(fk.get(k) != v for k, v in FOREIGN_KEY[1].items()):
        out.append(f"the store changed or dropped another tool's record {FOREIGN_KEY[0]!r}: {fk!r}")
    rec = store.get(FOREIGN_FIELD[0])
    if not isinstance(rec, dict) or rec.get(FOREIGN_FIELD[1]) != FOREIGN_FIELD[2]:
        out.append(f"the store record {FOREIGN_FIELD[0]!r} lost its unknown field {FOREIGN_FIELD[1]!r}")
    else:
        ids = rec.get("ids") if isinstance(rec.get("ids"), dict) else {}
        if not isinstance(ids.get("doi"), list) or "10.1038/nature14539" not in id_set(ids.get("doi")):
            out.append(f"{FOREIGN_FIELD[0]}: a DOI written as a list is now {ids.get('doi')!r}")
        if ids.get("pmid") != FOREIGN_IDS["pmid"]:
            out.append(f"{FOREIGN_FIELD[0]}: the unknown identifier kind 'pmid' is now {ids.get('pmid')!r}")
    prev = ctx.get("prev")
    if prev is not None:
        for i, key in corpus.keys.items():
            if (ctx["prev_partners"].get(i, frozenset()) | {i}) & ctx["touched"]:
                continue
            own = own_dois(ctx, i, key)
            for kind, mine in (("doi", own), ("arxiv", {d.split("arxiv.", 1)[1] for d in own if "arxiv." in d})):
                lost = (stored_ids(prev, ctx["prev_keys"][i], kind) & mine) - stored_ids(obs, key, kind)
                if lost:
                    out.append(f"{key} lost its stored {kind} {sorted(lost)}")
    return out


def check_9(ctx: dict, obs: dict) -> list[str]:
    """Queued only for a ground-truth reason or after two asking runs left it unresolved."""
    out = []
    for i, key in ctx["corpus"].keys.items():
        if key in obs["queued"] and verdict(ctx["gt"], key) != "queued":
            runs = ctx["unresolved_runs"].get(i, 0) + (0 if ctx["offline"] else 1)
            if runs < 2:
                out.append(
                    f"{key} queued after {runs} asking run(s) left it unresolved; its ground truth is "
                    f"{verdict(ctx['gt'], key)}"
                )
    return out


CHECKS = {1: check_1, 2: check_2, 3: check_3, 4: check_4, 5: check_5, 7: check_7, 8: check_8, 9: check_9}


# ── Sequences ───────────────────────────────────────────────────────────────


def _edits_for(kind: str) -> list[tuple]:
    return {
        "typo": [("typo", i) for i in TYPO],
        "subtitle": [("subtitle", i) for i in SUBTITLE],
        "rekey": [("rekey", i) for i in REKEY],
        "swap": [("swap", i) for i in SWAP],
        "rules": [("rules",)],
        "review": [("review", r) for r in REVIEW],
    }[kind]


HOSTS = (
    "api.crossref.org",
    "doi.org",
    "api.datacite.org",
    "export.arxiv.org",
    "sparql.dblp.org",
    "api.openalex.org",
    "api.openreview.net",
    "api2.openreview.net",
    "papers.nips.cc",
    "proceedings.mlr.press",
    "jmlr.org",
    "iclr.cc",
    "neurips.cc",
    "icml.cc",
)
"""Every host the kernel may ask, in a fixed order (each draws its own fault),
so a seed names the same sequence whatever the fixtures hold."""


def generate(seed: int, host_list=HOSTS) -> list[dict]:
    """The run sequence of one seed: 3–5 steps of edits, offline or per-host faults."""
    rng = random.Random(seed)
    steps = []
    for n in range(rng.randint(3, 5)):
        edits = []
        if n and rng.random() < 0.6:
            for _ in range(rng.choice((1, 1, 2))):
                edits.append(list(rng.choice(_edits_for(rng.choice(EDIT_KINDS)))))
        offline = n > 0 and rng.random() < 0.12
        faults = {}
        if not offline and rng.random() < 0.8:
            for h in host_list:
                if rng.random() < 0.4:
                    faults[h] = rng.choice(FAULTS)
        steps.append({"edits": edits, "offline": offline, "faults": faults})
    return steps


def describe(steps: list[dict]) -> str:
    lines = []
    for n, s in enumerate(steps, 1):
        edits = ", ".join(":".join(e) for e in s["edits"]) or "none"
        net = (
            "offline" if s["offline"] else (", ".join(f"{h}={f}" for h, f in sorted(s["faults"].items())) or "healthy")
        )
        lines.append(f"  run {n}: edits {edits}; network {net}")
    return "\n".join(lines)


def play(
    steps: list[dict], kernel, answers: Answers, invariants=None, record: bool = False, root=None, trace=None
) -> dict:
    """Run one sequence and check the invariants after every run. Returns
    {invariant: (run number, first message)} for every invariant that failed;
    raises MissingFixture when a request has no recorded answer. `trace`, a
    list, receives (run, invariant, every message) for every failed check."""
    invariants = set(invariants or [*INVARIANTS, CRASH])
    failed: dict = {}
    with tempfile.TemporaryDirectory(prefix="bibfuzz-", dir=root) as tmp:
        world = World(Path(tmp) / "w", kernel, answers, record)
        corpus = Corpus()
        world.bib.write_text(corpus.original)
        seed_foreign_store(world)
        prev, prev_keys, prev_partners = None, dict(corpus.keys), {}
        unresolved_runs: dict = {}
        for n, step in enumerate(steps, 1):
            corpus.touched, corpus.rules_changed = set(), False
            try:
                for e in step["edits"]:
                    corpus.apply(tuple(e), world)
            except AssertionError as e:
                failed.setdefault(HARNESS, (n, str(e)))
                break
            gt = ground_truth(corpus, kernel, answers, record)
            texts = {"world": read_bib(world.bib.read_text()), "gt": read_bib(corpus.gt_text)}
            inputs = {i: [t[k] for t in texts.values() if k in t] for i, k in corpus.keys.items()}
            try:
                obs = world.run(step["offline"], step["faults"])
            except MissingFixture:
                raise
            except Exception as e:  # noqa: BLE001 — the kernel raised: reported as a crash
                failed.setdefault(CRASH, (n, f"{type(e).__name__}: {e} @ {traceback.extract_tb(e.__traceback__)[-1]}"))
                break
            if obs["errors"] and CRASH in invariants:  # an exception the kernel confined to one entry
                failed.setdefault(CRASH, (n, f"internal error: {obs['errors'][0]}"))
            other = {}
            for i in corpus.keys:
                mine = WORKS[corpus.work[i]]
                other[i] = {d for w in WORKS.values() if w is not mine for d in w.dois} - mine.dois
            ctx = {
                "corpus": corpus,
                "gt": gt,
                "prev": prev,
                "prev_keys": prev_keys,
                "prev_partners": prev_partners,
                "inputs": inputs,
                "other_dois": other,
                "touched": set(corpus.touched),
                "rules_changed": corpus.rules_changed,
                "offline": step["offline"],
                "unresolved_runs": unresolved_runs,
            }
            for inv, check in CHECKS.items():
                if inv in invariants and (inv not in failed or trace is not None):
                    msgs = check(ctx, obs)
                    if msgs:
                        failed.setdefault(inv, (n, msgs[0] + (f" (+{len(msgs) - 1} more)" if len(msgs) > 1 else "")))
                        if trace is not None:
                            trace.append((n, inv, msgs))
            if 6 in invariants and (6 not in failed or trace is not None):
                probe_world = world.copy(Path(tmp) / f"probe{n}")
                probe = probe_world.run()
                shutil.rmtree(probe_world.root, ignore_errors=True)
                msgs = check_6(ctx, probe)
                if msgs:
                    failed.setdefault(6, (n, msgs[0] + (f" (+{len(msgs) - 1} more)" if len(msgs) > 1 else "")))
                    if trace is not None:
                        trace.append((n, 6, msgs))
            ids_of = corpus.ids_of()
            for i, key in corpus.keys.items():
                if not step["offline"]:
                    unresolved_runs[i] = unresolved_runs.get(i, 0) + 1 if verdict(obs, key) != "settled" else 0
            prev, prev_keys = obs, dict(corpus.keys)
            prev_partners = {i: partners(obs, k, ids_of) for i, k in corpus.keys.items()}
    return failed


def signature(msg: str) -> str:
    """A failure message reduced to its kind: entries by their corpus id (a
    rekeyed one under its original key), numbers and details dropped."""
    for old, new in REKEY.items():
        msg = msg.replace(new, old)
    msg = re.sub(r"\(\+\d+ more\)|https?://\S+|“[^”]*”|'[^']*'|\[[^\]]*\]|\([^)]*\)|\{[^}]*\}", "", msg)
    return " ".join(re.sub(r"\d+", "#", msg).split())[:100]


def shrink(steps: list[dict], inv, kernel, answers: Answers, budget: int = 60) -> list[dict]:
    """The shortest sequence found that still fails `inv` the same way (the
    same `signature` as the first failure): truncate after the failing run,
    then drop runs, faults and edits one at a time while it fails."""
    tries = [0]
    got = play(steps, kernel, answers, invariants={inv})
    if inv not in got:
        return steps
    want = signature(got[inv][1])

    def fails(cand) -> bool:
        if tries[0] >= budget or not cand:
            return False
        tries[0] += 1
        trace: list = []
        try:
            play(cand, kernel, answers, invariants={inv}, trace=trace)
        except MissingFixture:
            return False
        return any(signature(m) == want for _, i, msgs in trace if i == inv for m in msgs)

    best = copy.deepcopy(steps[: got[inv][0]])
    changed = True
    while changed and tries[0] < budget:
        changed = False
        for n in range(len(best)):
            cand = best[:n] + best[n + 1 :]
            if cand and fails(cand):
                best, changed = cand, True
                break
        if changed:
            continue
        for n, s in enumerate(best):
            simpler = []
            if s["offline"]:
                simpler.append({**s, "offline": False, "faults": {}})
            if len(s["faults"]) > 1:
                simpler += [{**s, "faults": {h: f}} for h, f in sorted(s["faults"].items())]
            simpler += [{**s, "faults": {x: y for x, y in s["faults"].items() if x != h}} for h in sorted(s["faults"])]
            simpler += [{**s, "edits": [x for x in s["edits"] if x != e]} for e in s["edits"]]
            for alt in simpler:
                cand = best[:n] + [alt] + best[n + 1 :]
                if fails(cand):
                    best, changed = cand, True
                    break
            if changed:
                break
    return best


def fuzz(seeds, kernel_path: Path = KERNEL, invariants=None, record: bool = False, stop_at=None):
    """Play every seed (until one reports invariant `stop_at`, or a fixture is
    missing); returns {seed: {invariant: (run, message)}} and the steps."""
    kernel, answers = load_kernel(kernel_path), Answers()
    results, plans = {}, {}
    for seed in seeds:
        plans[seed] = generate(seed)
        try:
            results[seed] = play(plans[seed], kernel, answers, invariants, record)
        except MissingFixture as e:
            results[seed] = {MISSING: (0, str(e))}
        if record:
            answers.save()
        if stop_at is not None and (stop_at in results[seed] or MISSING in results[seed]):
            break
    return results, plans


# ── Running many seeds, and the report ─────────────────────────────────────


def _worker(args):
    seeds, kernel_path, invariants, record, quiet = args
    results, plans = {}, {}
    for s in seeds:
        r, pl = fuzz([s], Path(kernel_path), invariants, record=record)
        results.update(r)
        plans.update(pl)
        if not quiet:
            print(f"seed {s}: {sorted(map(str, r[s])) or 'clean'}", file=sys.stderr, flush=True)
    return results, plans


def _shrink_worker(args):
    steps, inv, kernel_path, budget = args
    return shrink(steps, inv, load_kernel(Path(kernel_path)), Answers(), budget)


def _pool(jobs: int):
    import multiprocessing

    return concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("spawn"))


def run_seeds(seeds, kernel_path=KERNEL, invariants=None, jobs: int = 1, record: bool = False, quiet: bool = False):
    """Play `seeds` on `jobs` processes; returns (results, plans) as `fuzz`."""
    seeds = list(seeds)
    if jobs <= 1:
        return _worker((seeds, str(kernel_path), invariants, record, quiet))
    results, plans = {}, {}
    with _pool(jobs) as pool:
        chunks = [(seeds[i::jobs], str(kernel_path), invariants, record, quiet) for i in range(jobs) if seeds[i::jobs]]
        for r, pl in pool.map(_worker, chunks):
            results.update(r)
            plans.update(pl)
    return results, plans


def first_failures(results: dict) -> tuple[dict, dict]:
    """(invariant → first failing seed, invariant → number of failing seeds)."""
    first, count = {}, {}
    for seed in sorted(results):
        for inv in results[seed]:
            count[inv] = count.get(inv, 0) + 1
            first.setdefault(inv, seed)
    return first, count


def shrink_all(first: dict, plans: dict, kernel_path=KERNEL, jobs: int = 1, budget: int = 60) -> dict:
    """The shortest reproduction of each invariant's first failing seed."""
    todo = [(inv, seed) for inv, seed in first.items() if inv not in (CRASH, MISSING, HARNESS)]
    if not todo:
        return {}
    args = [(plans[seed], inv, str(kernel_path), budget) for inv, seed in todo]
    if jobs <= 1:
        outs = [_shrink_worker(x) for x in args]
    else:
        with _pool(min(jobs, len(todo))) as pool:
            outs = list(pool.map(_shrink_worker, args))
    return {inv: o for (inv, _), o in zip(todo, outs, strict=True)}


def report(results: dict, plans: dict, shrunk: dict, invariants=None, wall: float | None = None) -> str:
    """The summary table, then each invariant's first failure with its run
    sequence and its shortest reproduction."""
    first, count = first_failures(results)
    seeds = sorted(results)
    lines = [
        f"seeds run: {len(seeds)} ({seeds[0]}–{seeds[-1]}); seeds with any failure: "
        f"{sum(1 for f in results.values() if f)}" + (f"; wall {wall:.0f} s" if wall is not None else ""),
        "",
        f"{'invariant':<75} {'failing seeds':>13} {'first seed':>10}",
    ]
    for inv in [*INVARIANTS, CRASH, MISSING, HARNESS]:
        if invariants and inv not in invariants and inv not in (CRASH, MISSING, HARNESS):
            continue
        name = f"{inv}. {INVARIANTS[inv]}" if inv in INVARIANTS else {CRASH: "crash: the run raised"}.get(inv, inv)
        lines.append(f"{name:<75} {count.get(inv, 0):>13} {first.get(inv, '—'):>10}")
    for inv, seed in sorted(first.items(), key=lambda t: str(t[0])):
        run, msg = results[seed][inv]
        lines += ["", f"invariant {inv}, first failing seed {seed} (run {run}): {msg}", describe(plans[seed])]
        if inv in shrunk:
            lines += [f"  shortest reproduction ({len(shrunk[inv])} run(s)):", describe(shrunk[inv])]
    return "\n".join(lines)


# ── pytest entry points ─────────────────────────────────────────────────────


def test_fuzz_ci_seeds():
    """The gate: the CI seeds replay clean (a failure is reported with its
    seed, its run sequence and a shrunk reproduction)."""
    jobs = min(len(CI_SEEDS), os.cpu_count() or 1)
    results, plans = run_seeds(CI_SEEDS, jobs=jobs, quiet=True)
    first, _ = first_failures(results)
    if first:
        shrunk = shrink_all(first, plans, jobs=jobs, budget=25)
        pytest.fail("the scenario fuzzer failed\n" + report(results, plans, shrunk), pytrace=False)


def test_fixtures_hold_no_credentials():
    """No recorded answer carries a key, token, cookie or contact address."""
    blob = "\n".join(p.read_text() for p in ANSWERS.glob("*.json"))
    assert blob, "no recorded answers: run `python3 tests/test_bib_audit_fuzz.py --record --seeds 30`"
    for pat in (r"mailto:", r"x-api-key", r"Authorization", r"Bearer ", r"Set-Cookie", r"LITREVIEW_CONTACT_EMAIL"):
        assert not re.search(pat, blob, re.IGNORECASE), pat


def test_unknown_request_is_a_test_error_naming_the_url():
    """A request without a recorded answer raises MissingFixture with its URL,
    never a 404 the kernel would read as an answer."""
    t = Transport(Answers())
    url = "https://api.crossref.org/works/10.9999/never-recorded"
    with pytest.raises(MissingFixture, match=re.escape(url)):
        t(urllib.request.Request(url))


def test_batches_compose_from_single_answers():
    """A Crossref DOI batch is answered from its members' recorded answers."""
    answers = Answers()
    singles = [k for k in answers.data if k.startswith("GET https://api.crossref.org/works?filter=doi:")]
    singles = [k for k in singles if split_batch(k.split(" ", 1)[1]) is None and answers.data[k]["status"] == 200][:2]
    assert len(singles) == 2
    urls = [k.split(" ", 1)[1] for k in singles]
    f = [urllib.parse.urlsplit(u).query.split("&")[0].split("=", 1)[1] for u in urls]
    batch = urls[0].replace("filter=" + f[0], "filter=" + f[0] + "," + f[1])
    assert split_batch(batch) == urls
    got = Transport(answers).answer("GET", batch, None)
    want = [m["DOI"] for u in urls for m in answers.data["GET " + u]["json"]["message"]["items"]]
    assert [m["DOI"] for m in got["json"]["message"]["items"]] == want


def test_ground_truth_agrees_with_the_corpus():
    """The healthy run of the corpus is what the corpus says (the fuzzer's
    oracle is only as good as this)."""
    kernel, answers = load_kernel(), Answers()
    gt = ground_truth(Corpus(), kernel, answers)
    problems = []
    for key, work in ENTRY_WORK.items():
        w = WORKS[work]
        if work == "unknown":
            if verdict(gt, key) != "queued":
                problems.append(f"{key}: no source knows it, yet it is {verdict(gt, key)}")
            continue
        if verdict(gt, key) != "settled" or level(gt, key) != "final":
            problems.append(f"{key}: {verdict(gt, key)} at {level(gt, key)}, not settled at `final`")
        if bool(marks(gt, key)) != w.marked:
            problems.append(f"{key}: marks {sorted(marks(gt, key), key=str)}")
        if rejected(gt, key) & w.dois:
            problems.append(f"{key}: its own DOI is in `rejected`")
        if stored_ids(gt, key) - w.dois:  # an entry's own DOI settles it; a dataset never becomes an article
            problems.append(f"{key}: settled on {sorted(stored_ids(gt, key) - w.dois)}, not its own DOI")
        f = gt["bib"][key]["fields"]
        if not _title_ok(f.get("title", ""), w.titles):
            problems.append(f"{key}: written title {f.get('title')!r}")
    wakefield = gt["bib"]["wakefield1998"]["fields"].get("title", "")
    if re.match(r"\W*retracted\b", wakefield, re.IGNORECASE):
        problems.append(f"wakefield1998: the entry is not left as is, its title now reads {wakefield!r}")
    if partners(gt, "silver2016", {k: k for k in ENTRY_WORK}) != {"silver2016", "silver2016go"}:
        problems.append("silver2016 and silver2016go (the same paper twice) were not merged")
    assert "10.1126/science.1094515" not in stored_ids(gt, "lecun2015doi"), "lecun2015doi keeps Hwang's DOI"
    assert not problems, "\n".join(problems)


# Small known-bad patches, one per invariant (a second for invariant 7's
# refused-host clause, keyed "7-refused"): (old text, new text, seeds to try).
# Each must match the kernel exactly once; a mutant the fuzzer does not report
# would mean its invariant is a check that cannot fail.
MUTANTS = {
    1: (  # an identifier the user wrote is taken on trust: its record is applied whatever work it names
        '    if t == "none" or a not in ("ok", "unknown") or (a == "unknown" and t != "exact"):\n',
        '    if not written and (t == "none" or a not in ("ok", "unknown") or (a == "unknown" and t != "exact")):\n',
        range(80),
    ),
    2: ('                res["notices"][:0] = res["update_notices"]\n', "", range(10)),
    3: ('            "level": c.get("level", "final"),\n', '            "level": "metadata",\n', range(10)),
    4: ("                    held.pop(kind)\n", "                    pass\n", range(60)),
    5: (
        '                "rejected": sorted(work[i]["rejected"]),\n',
        '                "rejected": sorted(set(work[i]["rejected"]) | set(id_set_any(ids.get("doi")))),\n',
        range(3),
    ),
    6: ('    "cached",\n})\n', '    "cached",\n    "unchecked",\n})\n', range(20)),
    7: (
        "        attempts, net.attempts = net.attempts, 1\n",
        "        attempts, net.attempts = net.attempts, 2\n",
        range(30),
    ),
    8: (
        '                **{f: v for f, v in (store[k] if isinstance(store.get(k), dict) else {}).items() if f != "answer"},\n',
        "",
        range(2),
    ),
    9: ('        if out["incomplete"] >= 2:\n', '        if out["incomplete"] >= 1:\n', range(30)),
    "7-refused": ("_BREAK_AFTER = 3\n", "_BREAK_AFTER = 5\n", range(30)),  # a host failing 3 in a row asked on
}
_HELPERS = "\n\ndef id_set_any(v):\n    return v if isinstance(v, (list, tuple)) else [v] if v else []\n"


def kernel_copy(dest: Path, text: str | None = None, source: Path = KERNEL) -> Path:
    """`source` (or `text` in its place) copied to `dest/kernel.py` with the
    `references/` tables it reads beside it; returns the copy's path."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source.with_name("references"), dest / "references", dirs_exist_ok=True)
    (dest / "kernel.py").write_text(source.read_text() if text is None else text)
    return dest / "kernel.py"


def mutant(inv, tmp: Path, source: Path = KERNEL) -> Path:
    """A copy of the kernel at `source` with mutant `inv`'s known-bad patch, in `tmp`."""
    old, new, _ = MUTANTS[inv]
    src = Path(source).read_text()
    assert src.count(old) == 1, f"mutant {inv}: its anchor matches {src.count(old)} times in kernel.py; update MUTANTS"
    return kernel_copy(Path(tmp) / f"mutant{inv}", src.replace(old, new) + _HELPERS, Path(source))


@pytest.mark.parametrize("inv", sorted(MUTANTS, key=str))
def test_fuzzer_reports_each_invariant(inv, tmp_path):
    """Self-check: each invariant's known-bad patch is reported as that
    invariant, on a seed where the unpatched kernel is not (so the report is the
    patch's, not a failure the kernel already has)."""
    print(caught_mutant(inv, tmp_path))


def caught_mutant(mid, tmp: Path, kernel_path: Path = KERNEL) -> str:
    """Play mutant `mid`'s seeds until it fails its invariant in a way the
    unpatched kernel does not; returns that failure, else fails."""
    base, answers = load_kernel(kernel_path), Answers()
    bad = load_kernel(mutant(mid, tmp, kernel_path))
    inv = int(str(mid).split("-")[0])
    for seed in MUTANTS[mid][2]:
        steps, trace = generate(seed), []
        try:
            got = play(steps, bad, answers, invariants={inv}, trace=trace)
        except MissingFixture as e:
            pytest.fail(f"mutant {mid} asks for an answer never recorded (run --record with it): {e}")
        if inv not in got:
            continue
        mine = {signature(m) for _, i, msgs in trace if i == inv for m in msgs}
        before: list = []
        play(steps, base, answers, invariants={inv}, trace=before)
        theirs = {signature(m) for _, i, msgs in before if i == inv for m in msgs}
        if mine - theirs:
            return f"mutant {mid} caught on seed {seed}, run {got[inv][0]}: {got[inv][1]}"
    pytest.fail(f"the fuzzer did not report invariant {inv} on mutant {mid} beyond what the kernel already fails")


# ── Command line ────────────────────────────────────────────────────────────


def main(argv=None) -> int:
    """`--seeds N` seeds from `--start`, on `--jobs` processes; prints the table."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--seeds", type=int, default=len(CI_SEEDS))
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    p.add_argument("--kernel", default=str(KERNEL))
    p.add_argument("--invariants", default="", help="comma-separated subset to check (default: all)")
    p.add_argument("--record", action="store_true", help="fetch and store missing answers from the live services")
    p.add_argument("--no-shrink", action="store_true")
    p.add_argument("--json", help="write every result, plan and reproduction to this file")
    a = p.parse_args(argv)
    invs = {int(x) for x in a.invariants.split(",") if x} or None
    t0 = time.time()
    results, plans = run_seeds(range(a.start, a.start + a.seeds), a.kernel, invs, a.jobs, a.record)
    wall = time.time() - t0
    first, _ = first_failures(results)
    shrunk = {} if a.no_shrink else shrink_all(first, plans, a.kernel, a.jobs)
    print("\n" + report(results, plans, shrunk, invs, wall))
    if a.json:
        out = {
            "results": {s: {str(k): v for k, v in f.items()} for s, f in results.items()},
            "plans": plans,
            "shrunk": {str(k): v for k, v in shrunk.items()},
        }
        Path(a.json).write_text(json.dumps(out, indent=1))
    return 1 if first else 0


if __name__ == "__main__":
    sys.exit(main())

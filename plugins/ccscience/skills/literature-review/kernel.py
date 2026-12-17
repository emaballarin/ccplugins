"""
Literature-review helpers for Claude Code. There is no auto-injection: load
these by importing this file by its path (see SKILL.md). The public helpers are:

    verify_dois, crossref_lookup, search_openalex, expand_citations,
    extract_dois, style_pass, resolve_published, resolve_published_all,
    dedupe_records, to_bibtex, bibtex_tidy

The module has zero import-time side effects: the top level is imports,
function definitions, and literal constants only; everything that touches the
network or a subprocess happens inside a function body. No special runtime is
required — the polite-pool contact email comes from LITREVIEW_CONTACT_EMAIL
(none is sent while it is unset), the optional OpenAlex key from
OPENALEX_API_KEY, and the optional Semantic Scholar key from S2_API_KEY.
"""

import contextlib
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request


DOI_PATTERN = r"10\.\d{4,9}/[^\s\"'`\]\}—–&|]+"
_UA = "ccsci-literature-review/1.0"

_NET_ERRORS = (urllib.error.URLError, OSError, ValueError, http.client.HTTPException)
"""Everything a fetch-and-decode can raise, as a named tuple rather than an
inline ``except (A, B):``. A py314-targeted formatter rewrites the inline form
to PEP 758's unparenthesized ``except A, B:``, which is a SyntaxError on every
earlier interpreter — and this kernel must stay loadable under whichever Python
the agent's environment happens to provide. A name has no parens to strip."""

_RESOLVER_ERRORS = (RuntimeError, *_NET_ERRORS)
"""`_NET_ERRORS` plus the RuntimeError a resolver backend raises on a bad
response body. Same no-inline-tuple rule as above."""

_RETRY_ATTEMPTS = 4
_RETRY_BASE = 1.0
_RETRY_CAP = 120.0
"""The one retry policy of every network call here (`_open`): up to
`_RETRY_ATTEMPTS` attempts, waiting `_RETRY_BASE` seconds doubled each time,
or the server's Retry-After up to `_RETRY_CAP` seconds — a longer one is not
waited for: the request fails."""


class LookupFailed(RuntimeError):
    """A request that ended in a technical failure — a connection error, a
    timeout, a 429 or 5xx after the retries, a refusal — rather than an answer.
    Its message names the host and the reason ("api.crossref.org: HTTP 503")."""


def _transient(code: int) -> bool:
    """HTTP statuses worth retrying: 429 and every 5xx."""
    return code == 429 or 500 <= code < 600


class _Response:
    """A response read whole: `status` and the body (`read`), usable in `with`."""

    def __init__(self, status: int, body: bytes):
        self.status, self._body = status, body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None


def _open(req: urllib.request.Request, timeout: float, opener=None) -> _Response:
    """Send `req` and read its body under the retry policy: a connection error
    (a body cut short included), a timeout, HTTP 429 or a 5xx is retried with
    exponential backoff, honouring Retry-After up to `_RETRY_CAP` (a longer
    one is not waited for: the error is raised at once); any other 4xx is not
    retried (a 404 or 410 is the source's answer). Raises the last error once
    the attempts run out."""
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            with opener.open(req, timeout=timeout) if opener else urllib.request.urlopen(req, timeout=timeout) as r:
                return _Response(getattr(r, "status", 200), r.read())
        except urllib.error.HTTPError as e:
            ra = (e.headers or {}).get("Retry-After") if e.headers is not None else None
            told = float(ra) if ra and ra.strip().isdigit() else None
            if not _transient(e.code) or attempt == _RETRY_ATTEMPTS - 1 or (told or 0) > _RETRY_CAP:
                raise
            wait = told if told is not None else _RETRY_BASE * 2**attempt
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            if attempt == _RETRY_ATTEMPTS - 1:
                raise
            wait = _RETRY_BASE * 2**attempt
        time.sleep(wait)
    raise AssertionError("unreachable")


def _reason(e: BaseException) -> str:
    """A failure's short reason: "HTTP 503", "timeout", or the error's own words."""
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    why = getattr(e, "reason", e)
    if isinstance(why, TimeoutError) or "timed out" in str(why):
        return "timeout"
    return f"{type(e).__name__}: {why}"


def litrev_contact() -> str | None:
    """Contact email for polite-pool API headers (Crossref / doi.org ONLY —
    never sent to OpenAlex, which takes no contact email). Reads
    LITREVIEW_CONTACT_EMAIL; returns None when it is unset or blank.

    None means *send no ``mailto:`` at all*, which is deliberate. The polite
    pool exists so an operator can be contacted about their traffic, so a
    placeholder address is worse than none: it identifies nobody, and
    ``example.com`` is a reserved domain (RFC 2606) that no one can receive at.
    Every caller already appends the suffix only when this returns truthy, so
    an unconfigured install simply makes ordinary anonymous requests."""
    import os

    return (os.environ.get("LITREVIEW_CONTACT_EMAIL") or "").strip() or None


def litrev_openalex_key() -> str | None:
    """The OpenAlex API key from OPENALEX_API_KEY, or None to fall back to
    unauthenticated calls. OpenAlex's core corpus stays reachable without a key
    (subject to shared rate limits); a key mainly raises the per-request budget.
    OpenAlex takes no `mailto` parameter."""
    import os

    return os.environ.get("OPENALEX_API_KEY") or None


def litrev_openalex_key_ok(key: str, timeout: float = 10) -> bool | None:
    """Cheap key-aliveness probe: GET /rate-limit carrying ONLY api_key.
    With no other query parameters, a 4xx here cannot be a bad-parameter
    refusal, so it cleanly disambiguates a dual-cause request-path 403. Returns
    True when the key authenticates (2xx, or 429 = authenticated but over
    budget), False when the key is refused (other 4xx), None when unknown
    (network trouble) — callers treat None like True (soft-degrade)."""
    url = "https://api.openalex.org/rate-limit?api_key=" + urllib.parse.quote(key, safe="")
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    try:
        with _open(req, timeout):
            return True
    except urllib.error.HTTPError as e:
        if e.code == 429:
            return True
        return False if 400 <= e.code < 500 else None
    except Exception:  # noqa: BLE001 — best-effort network catch, degrade to None
        return None


def _lookup_failed(url: str, what: str) -> LookupFailed:
    """The error a `strict` helper raises for a failed request (never for a 404
    or 410, which are the source's answer), naming the host."""
    return LookupFailed(f"{urllib.parse.urlsplit(url).netloc}: {what}")


def litrev_openalex_get(url: str, timeout: float = 15, strict: bool = False) -> dict | None:
    """GET an api.openalex.org URL. When OPENALEX_API_KEY is set it is appended
    as ``api_key=`` (OpenAlex takes no ``mailto``); when it is absent the request
    goes out unauthenticated (OpenAlex's core corpus stays reachable keyless,
    subject to shared rate limits). With a key present, raises RuntimeError with
    an actionable message on 401/409 (key rejected/required) and on a 429 that
    survives the retries (usage limit — most commonly the daily budget, which
    resets at 00:00 UTC). A 403 is dual-cause on request paths — key rejected OR
    invalid query parameters — so it is disambiguated with one tiny /rate-limit
    probe: a confirmed-dead key raises; a live or unverifiable key returns None
    (soft-degrade, so callers' fallbacks still run). Without a key, transient
    and limit errors soft-degrade to None. Returns None on all other errors —
    or, with `strict`, None only for a 404 or 410 and `LookupFailed` for any
    other failure (a 403 under a live key included), so a caller can report
    it. Transient failures are retried first (`_open`)."""
    key = litrev_openalex_key()
    full = url
    if key:
        sep = "&" if "?" in url else "?"
        full = url + sep + "api_key=" + urllib.parse.quote(key, safe="")
    req = urllib.request.Request(full, headers={"User-Agent": _UA})
    try:
        with _open(req, timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if key and e.code in (401, 409):
            raise RuntimeError(
                f"OpenAlex rejected the API key (HTTP {e.code}). Re-check "
                "OPENALEX_API_KEY against https://openalex.org/settings/api, "
                "or unset it to fall back to keyless access — do not retry "
                "the same key."
            ) from None
        if key and e.code == 403:
            # Dual-cause status: disambiguate with the probe (see docstring).
            # Only a CONFIRMED-dead key raises; a live/unverifiable key means
            # the 403 was parameter-shaped.
            if litrev_openalex_key_ok(key, timeout) is False:
                raise RuntimeError(
                    "OpenAlex rejected the API key (HTTP 403, and the key "
                    "also failed a direct /rate-limit check). Re-check "
                    "OPENALEX_API_KEY against https://openalex.org/settings/api, "
                    "or unset it to fall back to keyless access."
                ) from None
            if strict:
                raise _lookup_failed(url, "HTTP 403") from None
            return None
        if e.code == 429 and key:
            # The retries are spent: a burst 429 clears in seconds, a budget 429 does not.
            raise RuntimeError(
                "The OpenAlex API key is over its usage limit (HTTP 429) "
                "— most commonly the daily budget is exhausted (resets at "
                "00:00 UTC). Continue with the non-OpenAlex sources."
            ) from None
        if strict and e.code not in (404, 410):
            raise _lookup_failed(url, f"HTTP {e.code}") from None
        return None
    except Exception as e:  # noqa: BLE001 — best-effort network catch, degrade to None
        if strict:
            raise _lookup_failed(url, _reason(e)) from None
        return None


def litrev_get(url: str, timeout: float = 15, strict: bool = False) -> dict | None:
    """GET `url` and JSON-decode, under the retry policy (`_open`). None on any
    error — or, with `strict`, None only for a 404 or 410 (the source's answer)
    and `LookupFailed` for any other failure, so a caller can report it."""
    c = litrev_contact()
    ua = _UA + (f" (mailto:{c})" if c else "")
    ua = ua.encode("ascii", "ignore").decode("ascii")
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    try:
        with _open(req, timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if strict and e.code not in (404, 410):
            raise _lookup_failed(url, f"HTTP {e.code}") from None
        return None
    except Exception as e:  # noqa: BLE001 — best-effort network catch, degrade to None
        if strict:
            raise _lookup_failed(url, _reason(e)) from None
        return None


def quote_doi_path(doi: str) -> str:
    """URL-encode a DOI path; unquote each segment first so a pre-encoded
    %28 stays single-encoded (caller may pass either form)."""
    return "/".join(urllib.parse.quote(urllib.parse.unquote(seg), safe="") for seg in doi.split("/"))


def crossref_year(m: dict) -> int | None:
    """Safely extract the publication year from a CrossRef `message` record."""
    dp = (m.get("published") or {}).get("date-parts") or [[None]]
    return (dp[0] or [None])[0]


def short_authors(names: list[str]) -> str | None:
    """Collapse an author list to note form: first three names,
    semicolon-separated (names may carry internal commas), then 'et al.'
    when more authors exist or any entry is nameless. Returns None when the
    record carries no author names at all.

    Authors ride in every helper's default output so that working notes built
    from them keep the name next to the DOI and year — an `(Author Year)`
    citation written from an authorless note gets its names from parametric
    memory, which supplies plausible names, not the paper's."""
    kept = [n.strip() for n in names if n and n.strip()]
    if not kept:
        return None
    more = len(names) > 3 or len(kept) < len(names)
    return "; ".join(kept[:3]) + (" et al." if more else "")


def crossref_authors(m: dict) -> str | None:
    """Note-form author names (family names) from a CrossRef `message` record."""
    return short_authors([a.get("family") or a.get("name") or "" for a in (m.get("author") or [])])


def openalex_authors(w: dict) -> str | None:
    """Note-form author names (full display names) from an OpenAlex work record."""
    return short_authors([((a.get("author") or {}).get("display_name") or "") for a in (w.get("authorships") or [])])


def litrev_head(url: str, timeout: float = 10) -> int | None:
    """HEAD `url` WITHOUT following redirects; return the origin server's own
    status (so doi.org returns 302 for a registered DOI and 404 for an
    unregistered one — not the publisher's status), under the retry policy
    (`_open`). Returns None only when no status could be obtained
    (connection/timeout)."""
    c = litrev_contact()
    ua = (_UA + (f" (mailto:{c})" if c else "")).encode("ascii", "ignore").decode("ascii")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": ua}, method="HEAD")
    try:
        with _open(req, timeout, opener) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:  # noqa: BLE001 — best-effort network catch, degrade to None
        return None


DO_NOT_CITE_UPDATES = frozenset({"retraction", "partial_retraction", "withdrawal", "removal"})
"""Crossref update types that take a work, or part of it, out of the citable
record: citing it as is would present withdrawn findings as standing. Of the
types Crossref documents (Crossmark), `expression_of_concern` is deliberately
not here: it is an editor's warning while questions are open, which may end in
a retraction or be lifted, so it is reported (`concern`) but the work is not
dropped. Corrections, errata, addenda, clarifications and new versions or
editions only amend it and are listed in `updates`."""

_TITLE_MARK = re.compile(r"^\s*(?:RETRACTED|WITHDRAWN|REMOVED)(?:\s+ARTICLE)?\s*:", re.IGNORECASE)
"""The title prefix publishers put on a work they pulled ("RETRACTED:",
"RETRACTED ARTICLE:", "WITHDRAWN:", "REMOVED:"): a fallback for a record whose
update metadata is missing. Checked only on records that are not themselves a
notice, since a notice may be titled "Retracted: <the paper's title>"."""


def crossref_updates(m: dict) -> dict:
    """What a Crossref `message` record says about updates, as
    ``{"updates": [...], "notice_for": [...]}``.

    ``updates`` are the notices that apply to THIS work: every `updated-by`
    entry (Crossref's place for them on the updated work, Retraction Watch's
    data included), plus any `update-to` entry naming the record's own DOI (a
    publisher marking the work in place). ``notice_for`` lists the other works
    this record is itself a notice about (its `update-to` entries naming another
    DOI). Each item is ``{"type", "doi", "source", "date"}``, one per
    (type, notice DOI), sources merged, earliest date kept, in date order."""
    own = str(m.get("DOI") or "").lower()

    def items(field: str) -> list[dict]:
        out = []
        for x in m.get(field) or []:
            if not isinstance(x, dict) or not x.get("type"):
                continue
            parts = ((x.get("updated") or {}).get("date-parts") or [[]])[0] or []
            date = "-".join(f"{int(p):02d}" for p in parts if p is not None) or None
            out.append({
                "type": str(x["type"]).lower(),
                "doi": str(x.get("DOI") or "").lower() or None,
                "source": x.get("source"),
                "date": date,
            })
        return out

    def merged(rows: list[dict]) -> list[dict]:
        by_key: dict[tuple, dict] = {}
        for r in rows:
            k = (r["type"], r["doi"])
            if k not in by_key:
                by_key[k] = {**r, "source": [s for s in (r["source"],) if s]}
                continue
            seen = by_key[k]
            if r["source"] and r["source"] not in seen["source"]:
                seen["source"].append(r["source"])
            if r["date"] and (not seen["date"] or r["date"] < seen["date"]):
                seen["date"] = r["date"]
        return sorted(by_key.values(), key=lambda r: (r["date"] or "9999", r["type"], r["doi"] or ""))

    to = items("update-to")
    on_self = [r for r in to if r["doi"] == own or r["doi"] is None]
    # A new version or edition names its predecessor in `update-to` without being a notice.
    about_others = [r for r in to if r not in on_self and r["type"] not in ("new_version", "new_edition")]
    return {"updates": merged(items("updated-by") + on_self), "notice_for": merged(about_others)}


def verify_dois(dois: list[str]) -> dict[str, dict]:
    """Resolve each DOI against CrossRef, with a doi.org HEAD fallback for
    DataCite/mEDRA/arXiv DOIs. Returns {doi: {ok, title?, authors?, year?,
    journal?, retracted?, concern?, updates?, notice_for?, registry?, error?,
    failed?}} where:
      ok=True  — resolves (CrossRef hit, or doi.org 2xx/3xx);
      ok=False — does NOT resolve (doi.org 404/410; likely fabricated or typo);
      ok=None  — could not be verified (a source failed); do not flag as
                 fabricated.
    `failed` lists each source that gave no answer and why ("api.crossref.org:
    HTTP 503") — kept apart from a not-found: a DOI Crossref could not be asked
    about has `registry` None (unknown), not "non-crossref".
    On a CrossRef hit (see `crossref_updates` for where Crossref puts these):
      retracted  — True when the work is retracted, partially retracted,
                   withdrawn or removed (`DO_NOT_CITE_UPDATES`), or its title
                   carries the publisher's "RETRACTED:"-style mark: do not cite
                   it as is;
      concern    — True when an expression of concern is recorded: cite it
                   only with the concern stated, and check what became of it;
      updates    — every notice on the work, corrections included;
      notice_for — non-empty when this DOI is itself a notice (a retraction,
                   a correction, …) about the works it lists: cite the work,
                   not the notice, unless the notice is the point.
    `retracted` is None when the registry is non-CrossRef or the lookup was
    unverified: no update metadata was read."""
    out: dict[str, dict] = {}
    for d in dois:
        d = d.strip()
        # No registration agency uses `.`/`..`/empty path segments in a DOI
        # suffix; reject up-front so a server/CDN that dot-segment-normalizes
        # can't make a fabricated identifier appear to resolve. Decode the WHOLE
        # string first then split, so encoded `..` (`%2E%2E`) and encoded
        # slashes carrying `..` (`a%2F..%2Fb`) both surface as a `..` segment.
        segs = urllib.parse.unquote(d).split("/")
        if any(seg in ("", ".", "..") for seg in segs[1:]):
            out[d] = {"ok": False, "error": "dot-segment in DOI"}
            continue
        enc = quote_doi_path(d)
        failed: list[str] = []
        try:
            j = litrev_get(f"https://api.crossref.org/works/{enc}", strict=True)
        except LookupFailed as e:
            j = None
            failed.append(str(e))
        time.sleep(0.06)
        if j and "message" in j:
            m = j["message"]
            title = (m.get("title") or [""])[0]
            upd = crossref_updates(m)
            kinds = {u["type"] for u in upd["updates"]}
            retracted = bool(kinds & DO_NOT_CITE_UPDATES) or (
                not upd["notice_for"] and bool(_TITLE_MARK.match(title or ""))
            )
            out[d] = {
                "ok": True,
                "title": title,
                "authors": crossref_authors(m),
                "year": crossref_year(m),
                "journal": (m.get("container-title") or [""])[0],
                "retracted": retracted,
                "concern": "expression_of_concern" in kinds,
                "updates": upd["updates"],
                "notice_for": upd["notice_for"],
                "registry": "crossref",
            }
            continue
        # CrossRef miss OR transient — doi.org is the authoritative resolver
        # across all registration agencies, so its verdict decides ok.
        code = litrev_head(f"https://doi.org/{enc}")
        if code is not None and 200 <= code < 400:
            out[d] = {"ok": True, "registry": None if failed else "non-crossref", "retracted": None}
        elif code in (404, 410):
            out[d] = {"ok": False}
        else:
            failed.append(f"doi.org: {f'HTTP {code}' if code else 'no answer (network)'}")
            out[d] = {"ok": None, "error": f"unverified ({failed[-1]})", "retracted": None}
        if failed:
            out[d]["failed"] = failed
    return out


def crossref_lookup(ref_string: str) -> dict | None:
    """Find a DOI from a free-text citation (author/title/year). Returns the
    top CrossRef match as {doi, title, authors, year, score}, or None when
    Crossref has no match. Use when you have a citation's details but not its
    DOI — this is the alternative to guessing. A request that failed (after the
    retries) raises `LookupFailed` naming the host and reason, so "no match"
    and "could not ask" never look alike."""
    q = urllib.parse.quote(ref_string)
    j = litrev_get(f"https://api.crossref.org/works?query.bibliographic={q}&rows=1", strict=True)
    items = (j or {}).get("message", {}).get("items", [])
    if not items:
        return None
    m = items[0]
    return {
        "doi": m.get("DOI"),
        "title": (m.get("title") or [""])[0],
        "authors": crossref_authors(m),
        "year": crossref_year(m),
        "score": m.get("score"),
    }


def search_openalex(query: str, n: int = 10, filters: str = "") -> list[dict]:
    """Search OpenAlex (open scholarly index, ~250M works across all STEM
    fields — journals, conference proceedings, and preprints). Returns up to n
    hits as [{doi, title, authors, year, cited_by, venue, oa_url}]. `filters` is
    an OpenAlex filter string, e.g. 'from_publication_date:2022-01-01' or
    'type:article'. No hit is []; a request that failed (after the retries)
    raises `LookupFailed` naming the host and reason, and a configured
    OPENALEX_API_KEY that is rejected or over its daily budget raises
    RuntimeError; with no key set, requests go out unauthenticated — do not
    retry a rejected key anonymously mid-sweep, continue with the non-OpenAlex
    sources."""
    q = urllib.parse.quote(query)
    flt = f"&filter={filters}" if filters else ""
    j = litrev_openalex_get(
        f"https://api.openalex.org/works?search={q}&per-page={min(n, 25)}&sort=cited_by_count:desc{flt}", strict=True
    )
    out = []
    for w in (j or {}).get("results", [])[:n]:
        loc = w.get("primary_location") or {}
        venue = ((loc.get("source") or {}) or {}).get("display_name")
        out.append({
            "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
            "title": w.get("title"),
            "authors": openalex_authors(w),
            "year": w.get("publication_year"),
            "cited_by": w.get("cited_by_count"),
            "venue": venue,
            "oa_url": (w.get("open_access") or {}).get("oa_url"),
        })
    return out


def expand_citations(doi: str, n_backward: int = 50, n_forward: int = 15) -> dict:
    """One citation-graph step in both directions via OpenAlex.
    `references` is the backward step — the paper's own bibliography (outgoing
    citations), via `filter=cited_by:<id>`, sorted most-cited first.
    `cited_by` is the forward step — papers that cite this one (incoming
    citations), via `filter=cites:<id>`. Each entry is {doi, title, authors,
    year, cited_by}. Three OpenAlex requests total (up to five when a list
    query is retried without `authorships`); returns empty lists when the DOI
    is unknown to OpenAlex. A request that failed (after the retries) leaves
    its list empty and is named, with its reason, in `failed` — absent when
    everything answered. Raises RuntimeError only when a configured
    OPENALEX_API_KEY is rejected (401/409) or over its usage limit; with no key
    set, requests go out unauthenticated — do not retry a rejected key
    anonymously."""
    enc = quote_doi_path(doi)
    failed: list[str] = []

    def _get(url: str) -> dict | None:
        try:
            return litrev_openalex_get(url, strict=True)
        except LookupFailed as e:
            failed.append(str(e))
            return None

    work = _get(f"https://api.openalex.org/works/doi:{enc}?select=id")
    work_id = ((work or {}).get("id") or "").rsplit("/", 1)[-1]
    if not work_id:
        return {"references": [], "cited_by": [], **({"failed": failed} if failed else {})}

    def _rows(results: list) -> list[dict]:
        out = []
        for w in results or []:
            out.append({
                "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
                "title": w.get("title"),
                "authors": openalex_authors(w),
                "year": w.get("publication_year"),
                "cited_by": w.get("cited_by_count"),
            })
        return out

    def _list(filter_expr: str, n: int) -> list[dict]:
        base = f"https://api.openalex.org/works?filter={filter_expr}&sort=cited_by_count:desc&per-page={min(n, 100)}"
        seen = len(failed)
        j = _get(base + "&select=doi,title,publication_year,cited_by_count,authorships")
        if j is None and len(failed) > seen:
            # A rejected `select` fails like an outage; one query without
            # `authorships` makes the worst case an authorless expansion.
            j = _get(base + "&select=doi,title,publication_year,cited_by_count")
            if j is not None:
                del failed[seen:]
        return _rows((j or {}).get("results", []))

    out = {
        "references": _list(f"cited_by:{work_id}", n_backward),
        "cited_by": _list(f"cites:{work_id}", n_forward),
    }
    return {**out, "failed": failed} if failed else out


def html_decode(s: str) -> str:
    """Minimal HTML entity decode for DOI extraction (lt/gt/amp/nbsp/slash)."""
    for a, b in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&"), ("&nbsp;", " "), ("&#x2F;", "/"), ("&#47;", "/")):
        s = s.replace(a, b)
    return s


def extract_dois(text: str) -> list[str]:
    """Pull every DOI-looking string from `text` (for feeding to verify_dois).
    HTML-decoded, balanced-paren SICI, `</`-truncated, markdown/punct-stripped."""
    decoded = html_decode(text)
    out: set[str] = set()
    for m in re.findall(DOI_PATTERN, decoded):
        d = m.split("</")[0]
        if d.count("<") != d.count(">"):
            d = d.split("<")[0]
        # One end-anchored pass over ALL trailing punctuation, `.` included.
        # The full stop used to be handled separately, *after* this — so
        # `**10.x/y**.` stripped nothing here (no `.` in the class, hence no
        # match at the end) and the later period-strip left the asterisks
        # stranded. Folding `.` in makes the pass order-independent and lets
        # mixed runs like `**.` or `.,` go in one bite.
        d = re.sub(r"(?:\*\*|__|[_\]\*>`,;:.])+$", "", d)
        while d.endswith(")") and d.count("(") < d.count(")"):
            d = d[:-1]
        if len(d) > 8:
            out.add(d)
    return sorted(out)


def style_pass(draft: str) -> dict:
    """Deterministic prose lint. Returns {ok, issues:[{code,note}]} where each
    code is one of EMDASH/HONEST/PROCNOTE/PARENDOI/LONGHEAD/FLATSTRUCT.

    No LLM call by design: drafts routinely quote web/paper-retrieved
    third-party text, and a free-text fix hint the agent is instructed to
    apply would be an indirect-injection channel. The deterministic regex
    codes are the load-bearing checks."""
    issues: list[dict] = []
    w = len(draft.split()) or 1
    em = draft.count("—")
    if em > 6 and 1000 * em / w > 8:
        issues.append({
            "code": "EMDASH",
            "note": f"{em} em-dashes ({1000 * em / w:.0f}/1kw); replace most with comma/colon/period, keep at most one per paragraph",
        })
    m = re.search(
        r"\b(the\s+|an?\s+)?honest(ly)?\s+(answer|summary|read|reading|look|perspective|assessment|appraisal|take|view)\b",
        draft,
        re.IGNORECASE,
    )
    if m:
        issues.append({
            "code": "HONEST",
            "note": f"{m.group(0)!r}: drop the framing, write the sentence it was guarding",
        })
    if re.search(
        r"(DOIs?\s+(were\s+)?verif|verified against (CrossRef|PubMed)|no retraction|current as of)",
        draft,
        re.IGNORECASE,
    ):
        issues.append({"code": "PROCNOTE", "note": "process-narration line present; delete it"})
    if re.search(r"\]\(https://doi\.org/[^)\s]*\([^)\s]*\)", draft):
        issues.append({
            "code": "PARENDOI",
            "note": "DOI href contains literal ( ); URL-encode as %28 %29 so the markdown link survives simpler renderers",
        })
    h2 = [ln for ln in draft.split("\n") if ln.startswith("## ")]
    long_h2 = [ln for ln in h2 if len(ln.split()) > 8]
    if len(long_h2) >= 2:
        issues.append({
            "code": "LONGHEAD",
            "note": f"{len(long_h2)} headings read as sentences; shorten to <=6-word noun phrases",
        })
    if len(h2) >= 7 and not any(ln.startswith("### ") for ln in draft.split("\n")):
        issues.append({
            "code": "FLATSTRUCT",
            "note": f"{len(h2)} top-level sections, no subsections; group related ## under a parent and demote to ###",
        })
    return {"ok": len(issues) == 0, "issues": issues}


# --- BibTeX pipeline: resolve preprints to version-of-record, dedupe, emit ---


def is_arxiv_doi(doi: str | None) -> bool:
    """True for an arXiv DataCite DOI (10.48550/arXiv.<id>) — i.e. a preprint
    identifier, not a version-of-record DOI."""
    return bool(doi) and doi.strip().lower().startswith("10.48550/arxiv.")


def _clean_doi(doi: str | None) -> str:
    """Bare DOI: strip whitespace and any https/http doi.org (or `doi:`) prefix."""
    d = (doi or "").strip()
    for p in ("https://doi.org/", "http://doi.org/", "doi:"):
        d = d.removeprefix(p)
    return d


def _norm_title(title: str | None) -> str:
    """Lowercased alnum-token form of a title, for fuzzy equality/dedupe."""
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def _title_matches(a: str | None, b: str | None) -> bool:
    """True when two titles are plausibly the same paper: exact normalized
    match, or token Jaccard >= 0.6 (guards against a spurious search top hit)."""
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    sa, sb = set(na.split()), set(nb.split())
    return bool(sa) and bool(sb) and len(sa & sb) / len(sa | sb) >= 0.6


def _doi_from_url(url: str | None) -> str | None:
    """Extract a bare DOI from a doi.org landing-page URL, else None."""
    if not url:
        return None
    m = re.search(r"doi\.org/(10\.\d{4,9}/\S+)", url)
    return m.group(1) if m else None


def _arxiv_id_from_doi(doi: str | None) -> str | None:
    """The arXiv id embedded in an arXiv DataCite DOI (10.48550/arXiv.<id>)."""
    if not is_arxiv_doi(doi):
        return None
    parts = re.split(r"arxiv\.", _clean_doi(doi), maxsplit=1, flags=re.IGNORECASE)
    return parts[1] if len(parts) > 1 else None


def _http_text(url: str, timeout: float = 15, accept: str | None = None, strict: bool = False) -> str | None:
    """GET `url` and return the decoded body as text (no JSON parse). Sends the
    polite-pool User-Agent and an optional Accept header (used for DOI content
    negotiation), under the retry policy (`_open`). Returns None on any
    network/decoding error — with `strict`, only on a 404 or 410, raising
    `LookupFailed` for any other failure."""
    c = litrev_contact()
    ua = (_UA + (f" (mailto:{c})" if c else "")).encode("ascii", "ignore").decode("ascii")
    headers = {"User-Agent": ua}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    try:
        with _open(req, timeout) as r:
            return r.read().decode("utf-8", "replace")
    except _NET_ERRORS as e:
        if strict and getattr(e, "code", None) not in (404, 410):
            raise _lookup_failed(url, _reason(e)) from None
        return None


def _published_dois_from_openalex_work(w: dict | None) -> list[str]:
    """Candidate version-of-record DOIs an OpenAlex work implies: its own DOI
    when that is not an arXiv DOI, then non-arXiv DOIs on its locations' landing
    pages — except a location OpenAlex marks as a submitted version (a copy of
    the preprint on another server). Candidates only: `_is_published_version`
    decides."""
    if not w:
        return []
    out = []
    own = _clean_doi(w.get("doi"))
    if own and not is_arxiv_doi(own):
        out.append(own)
    locs = list(w.get("locations") or [])
    pl = w.get("primary_location")
    if pl:
        locs = [pl, *locs]
    for loc in locs:
        if (loc or {}).get("version") == "submittedVersion":
            continue
        d = _doi_from_url((loc or {}).get("landing_page_url"))
        if d and not is_arxiv_doi(d) and d not in out:
            out.append(d)
    return out


def _openalex_published_dois(arxiv_id: str | None, title: str | None, strict: bool = False) -> list[str]:
    """OpenAlex candidates for a preprint's published DOI — from its arXiv
    DataCite DOI's work first, then from a title search's matching works. Empty
    when OpenAlex has only the preprint or no hit. A rejected or over-budget key
    raises RuntimeError, and with `strict` so does any other failed request (a
    404 excepted); `resolve_published` records each in `resolver_errors` and
    moves on to the next source."""
    select = "select=doi,title,primary_location,locations"
    out: list[str] = []
    if arxiv_id:
        w = litrev_openalex_get(
            f"https://api.openalex.org/works/doi:10.48550/arXiv.{urllib.parse.quote(arxiv_id, safe='')}?{select}",
            strict=strict,
        )
        out += _published_dois_from_openalex_work(w)
    if title:
        q = urllib.parse.quote(title)
        j = litrev_openalex_get(f"https://api.openalex.org/works?search={q}&per-page=5&{select}", strict=strict)
        for w in (j or {}).get("results", []):
            if _title_matches(title, w.get("title")):
                out += [d for d in _published_dois_from_openalex_work(w) if d not in out]
    return out


PUBLISHED_TYPES = frozenset({
    "journal-article",
    "proceedings-article",
    "book-chapter",
    "book-section",
    "book-part",
    "book",
    "monograph",
    "edited-book",
    "reference-entry",
    "report",
    "dissertation",
    "standard",
})
"""Crossref types a version of record can have. `posted-content` (a preprint
server's copy, a re-upload of the arXiv paper included) is not one."""


_TRANSLIT = str.maketrans({
    "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE",
    "đ": "d", "Đ": "D", "þ": "th", "Þ": "TH", "ı": "i",
})
"""Letters Unicode does not decompose into a base letter and an accent."""


def _fold(s: str | None) -> str:
    """Lower-case alphanumeric words of `s`, accents folded and the letters
    Unicode does not decompose transliterated (ø → o, ł → l, ß → ss, æ → ae, …)."""
    import unicodedata

    t = unicodedata.normalize("NFKD", str(s or "").translate(_TRANSLIT))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def _plain_text(t: str | None) -> str:
    r"""`t` without markup: Crossref's JATS/HTML tags (`<i>In vivo</i>`) and
    entities (`&amp;`), and LaTeX — accent commands keep their letter
    (`Schr\"odinger`, `\'{e}`, `\v{s}`, `{\i}`), other commands drop their name
    and keep their argument (`\emph{Deep}`), braces go."""
    import html

    t = html.unescape(re.sub(r"<[^>]+>", " ", str(t or "")))
    t = re.sub(r"\\([\"'`^~=.])\s*", "", t)  # \"o, \'{e}
    t = re.sub(r"\\[uvHcdbkr](?:\s+|(?=\{))", "", t)  # \v{s}, \c c
    t = re.sub(r"\\(aa|AA)(?![a-zA-Z])", lambda m: "å" if m[1] == "aa" else "Å", t)  # \aa, \AA
    t = re.sub(r"\\(ss|ae|AE|oe|OE|i|j|o|O|l|L)(?![a-zA-Z])", r"\1", t)  # \ss, \ae, \i, \o, \l
    t = re.sub(r"\\[a-zA-Z]+\*?", " ", t)  # \emph, \textit, …: the argument stays
    return t.replace("{", "").replace("}", "")


def _first_surname(authors) -> str | None:
    """The first author's surname, folded: from a list of names or Crossref
    author dicts, or from note form ("Vaswani; Shazeer et al.", "Ashish
    Vaswani; Noam Shazeer"). "Family, Given" and "Given Family" both work."""
    if not authors:
        return None
    first = authors[0] if isinstance(authors, (list, tuple)) else re.split(r";|\band\b", str(authors))[0]
    if isinstance(first, dict):
        first = first.get("family") or first.get("name") or ""
    first = re.sub(r"\bet al\.?$", "", _plain_text(first).strip()).strip()
    words = _fold(first.split(",")[0] if "," in first else first).split()
    return words[-1] if words else None


def _authors_text(authors) -> str:
    """Authors as plain text for a search query, whatever form they came in."""
    if isinstance(authors, (list, tuple)):
        return " ".join(str(a.get("family") or a.get("name") or "") if isinstance(a, dict) else str(a) for a in authors)
    return str(authors or "")


def _same_title(a: str | None, b: str | None) -> bool:
    """The same title once case, accents (Unicode or LaTeX), markup, punctuation
    and whitespace are set aside (`_plain_text`) — no fuzzy ratio: "…
    Recognition" and "… Recognition: A Survey" are two works."""

    def norm(t: str | None) -> str:
        return _fold(_plain_text(t))

    return bool(norm(a)) and norm(a) == norm(b)


def _is_published_version(doi: str, title: str | None, authors, year) -> bool:
    """Whether `doi` is a published version of the work the record describes.
    The record must give a title and authors (nothing else can tell the work
    apart). The candidate's Crossref record must be of a publication type
    (`PUBLISHED_TYPES`; a preprint server's copy is not, and neither is a notice
    about another work), must not predate the preprint's year by more than one,
    and must be the same work: `_same_title` and the same first-author surname.
    A DOI Crossref does not hold is not accepted."""
    mine = _first_surname(authors)
    if not title or not mine:
        return False
    j = litrev_get(f"https://api.crossref.org/works/{quote_doi_path(doi)}", strict=True)
    m = (j or {}).get("message")
    if not isinstance(m, dict) or m.get("type") not in PUBLISHED_TYPES:
        return False
    if crossref_updates(m)["notice_for"]:
        return False
    y = crossref_year(m)
    with contextlib.suppress(TypeError, ValueError):
        if year and y and int(y) < int(year) - 1:
            return False
    theirs = _first_surname(m.get("author") or [])
    cand = (m.get("title") or [""])[0]
    sub = (m.get("subtitle") or [""])[0]
    if sub and f" {_fold(_plain_text(sub))} " not in f" {_fold(_plain_text(cand))} ":
        cand = f"{cand}: {sub}"  # Crossref keeps a subtitle apart
    return mine == theirs and _same_title(title, cand)


def _arxiv_published_doi(arxiv_id: str | None, strict: bool = False) -> str | None:
    """The published DOI an arXiv record self-reports via its <arxiv:doi> field
    (authors register it once a paper appears), or a DOI embedded in its
    <arxiv:journal_ref>. None when arXiv knows only the preprint."""
    if not arxiv_id:
        return None
    txt = _http_text(
        f"http://export.arxiv.org/api/query?id_list={urllib.parse.quote(arxiv_id, safe='')}&max_results=1", strict=strict
    )
    if not txt:
        return None
    m = re.search(r"<arxiv:doi[^>]*>\s*([^<\s]+)\s*</arxiv:doi>", txt)
    if m:
        d = _clean_doi(html_decode(m.group(1)))
        if d and not is_arxiv_doi(d):
            return d
    jm = re.search(r"<arxiv:journal_ref[^>]*>(.*?)</arxiv:journal_ref>", txt, re.DOTALL)
    if jm:
        dm = re.search(DOI_PATTERN, html_decode(jm.group(1)))
        if dm and not is_arxiv_doi(dm.group(0)):
            return dm.group(0)
    return None


def _crossref_published_doi(title: str | None, authors: str | None, strict: bool = False) -> str | None:
    """Crossref title(+author) search for a preprint's published DOI, accepted
    only when the top hit's title matches (Jaccard guard) and is not itself an
    arXiv DOI."""
    if not title:
        return None
    q = title + (f" {_authors_text(authors)}" if authors else "")
    try:
        hit = crossref_lookup(q)
    except LookupFailed:
        if strict:
            raise
        return None
    if not hit:
        return None
    d = _clean_doi(hit.get("doi"))
    if d and not is_arxiv_doi(d) and _title_matches(title, hit.get("title")):
        return d
    return None


def litrev_s2_key() -> str | None:
    """The Semantic Scholar API key from S2_API_KEY, or None. Without one,
    Semantic Scholar is not asked at all: its keyless shared pool answers 429
    to nearly every call (6 of 6 on 2026-12-16), so a keyless request only
    costs a retry delay."""
    import os

    return (os.environ.get("S2_API_KEY") or "").strip() or None


def _s2_published_doi(arxiv_id: str | None, timeout: float = 15, strict: bool = False) -> str | None:
    """Semantic Scholar externalIds.DOI for an arXiv id (Graph API), or None.
    Asked only with S2_API_KEY, sent as `x-api-key` (never in the URL); the
    contact address is not sent (it is for Crossref and doi.org). Retried
    under the policy (`_open`)."""
    key = litrev_s2_key()
    if not arxiv_id or not key:
        return None
    url = f"https://api.semanticscholar.org/graph/v1/paper/arXiv:{urllib.parse.quote(arxiv_id, safe='')}?fields=externalIds"
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "x-api-key": key})
    try:
        with _open(req, timeout) as r:
            obj = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError(f"Semantic Scholar refused S2_API_KEY (HTTP {e.code})") from None
        if strict and e.code not in (404, 410):
            raise _lookup_failed(url, f"HTTP {e.code}") from None
        return None
    except _NET_ERRORS as e:
        if strict:
            raise _lookup_failed(url, _reason(e)) from None
        return None
    ext = obj.get("externalIds") if isinstance(obj, dict) else None
    d = _clean_doi(ext.get("DOI") if isinstance(ext, dict) else None)
    return d if d and not is_arxiv_doi(d) else None


def resolve_published(record: dict) -> dict:
    """Attach the version-of-record DOI to a single preprint record.

    `record` is a dict that may carry `arxiv_id`, `doi`, `title`, `authors`,
    `year`. When it lacks a published DOI, look one up in order — OpenAlex
    locations, the arXiv <arxiv:doi>/journal-ref, Crossref title+author search,
    Semantic Scholar externalIds — and return a copy whose `doi` is the
    published DOI, with the arXiv id preserved as `arxiv_id` and `resolved_from`
    naming the source. Every candidate must pass `_is_published_version`: a
    Crossref publication of the same work (the same title and first author),
    not another preprint server's copy or a paper with a similar title; a record
    lacking a title or authors is never resolved. Every failure of a source —
    a refused API key, a network error, an HTTP error other than 404 — is listed
    in `resolver_errors` (source: host: what failed). If nothing passes
    (record already published, or still preprint-only), the record is returned
    with `arxiv_id` normalized and any arXiv DOI kept as the fallback
    identifier. Best-effort: never raises."""
    r = dict(record)
    doi = _clean_doi(r.get("doi"))
    arxiv_id = r.get("arxiv_id") or _arxiv_id_from_doi(doi)
    if arxiv_id:
        r["arxiv_id"] = arxiv_id
    if doi and not is_arxiv_doi(doi):
        r["doi"] = doi
        return r
    title, authors = r.get("title"), r.get("authors")
    if not title or not _first_surname(authors):
        # Without a title and authors no candidate can be shown to be this work.
        if doi:
            r["doi"] = doi
        return r
    sources = (  # strict: a failed request raises, and is reported in `resolver_errors`
        ("openalex", lambda: _openalex_published_dois(arxiv_id, title, strict=True)),
        ("arxiv", lambda: [_arxiv_published_doi(arxiv_id, strict=True)]),
        ("crossref", lambda: [_crossref_published_doi(title, authors, strict=True)]),
        ("semanticscholar", lambda: [_s2_published_doi(arxiv_id, strict=True)]),
    )
    tried: set[str] = set()
    for name, fn in sources:
        try:
            found = fn()
        except _RESOLVER_ERRORS as e:  # a refused key, a network error: every failure is said
            r.setdefault("resolver_errors", []).append(f"{name}: {type(e).__name__}: {e}")
            found = []
        for cand in (_clean_doi(d) for d in found if d):
            if not cand or cand.lower() in tried:
                continue
            tried.add(cand.lower())
            try:
                ok = _is_published_version(cand, title, authors, r.get("year"))
            except _RESOLVER_ERRORS as e:
                r.setdefault("resolver_errors", []).append(f"{name}: checking {cand}: {type(e).__name__}: {e}")
                ok = False
            if ok:
                r["doi"] = cand
                r["resolved_from"] = name
                return r
    if doi:
        r["doi"] = doi  # keep the arXiv DOI as the only identifier we have
    return r


def resolve_published_all(records: list[dict]) -> list[dict]:
    """`resolve_published` mapped over a list of records."""
    return [resolve_published(r) for r in records]


def _record_keys(r: dict) -> set[tuple[str, str]]:
    """Identity keys for dedupe: (kind, value) over DOI, normalized title,
    citation key, and arXiv id."""
    keys: set[tuple[str, str]] = set()
    doi = _clean_doi(r.get("doi")).lower()
    if doi:
        keys.add(("doi", doi))
    nt = _norm_title(r.get("title"))
    if nt:
        keys.add(("title", nt))
    ck = str(r.get("key") or r.get("citation_key") or "").strip().lower()
    if ck:
        keys.add(("key", ck))
    ax = str(r.get("arxiv_id") or "").strip().lower()
    if ax:
        keys.add(("arxiv", ax))
    return keys


def _merge_group(recs: list[dict]) -> dict:
    """Collapse records for the same work into one, preferring the published
    (non-arXiv) DOI and keeping the arXiv id as a secondary field. First-seen
    non-empty value wins per field."""
    merged: dict = {}
    for r in recs:
        for k, v in r.items():
            if v not in (None, "", []):
                merged.setdefault(k, v)
    dois = [_clean_doi(r.get("doi")) for r in recs if r.get("doi")]
    pub = next((d for d in dois if not is_arxiv_doi(d)), None)
    ax_doi = next((d for d in dois if is_arxiv_doi(d)), None)
    if pub:
        merged["doi"] = pub
    elif ax_doi:
        merged["doi"] = ax_doi
    ax_id = next((r.get("arxiv_id") for r in recs if r.get("arxiv_id")), None) or _arxiv_id_from_doi(ax_doi)
    if ax_id:
        merged["arxiv_id"] = ax_id
    return merged


def dedupe_records(records: list[dict]) -> list[dict]:
    """Collapse duplicate records into one entry each. A (preprint, published)
    pair merges under the published DOI when the two share a normalized title;
    records are further deduped by DOI, normalized title, citation key, and
    arXiv id. The survivor keeps the published DOI as its dedupe pin and carries
    the arXiv id as a secondary field. First-seen order is preserved."""
    groups: list[dict] = []
    for r in records:
        ks = _record_keys(r)
        target = next((g for g in groups if g["keys"] & ks), None)
        if target is None:
            groups.append({"keys": set(ks), "recs": [r]})
        else:
            target["keys"] |= ks
            target["recs"].append(r)
    return [_merge_group(g["recs"]) for g in groups]


def to_bibtex(dois: list[str], timeout: float = 20) -> dict[str, str]:
    """Fetch a BibTeX entry per DOI via DOI content negotiation: GET
    https://doi.org/<DOI> with `Accept: application/x-bibtex`. Returns
    {doi: bibtex} for the DOIs that resolved; a DOI doi.org does not know
    (404/410) is omitted, and one that could not be fetched (a failure after
    the retries) maps to an `@comment{…}` naming the source and reason, which
    BibTeX ignores — so a missing entry is never silent. Run verify_dois first
    so only real DOIs reach here; the returned entries KEEP the DOI field —
    stripping it is a downstream bibtex_tidy(drop_doi=True) choice, never done
    here."""
    out: dict[str, str] = {}
    for raw in dois:
        d = _clean_doi(raw)
        if not d:
            continue
        try:
            txt = _http_text(
                f"https://doi.org/{quote_doi_path(d)}", timeout=timeout, accept="application/x-bibtex", strict=True
            )
        except LookupFailed as e:
            out[d] = f"@comment{{to_bibtex: {d} not fetched ({e}); re-run to retry}}"
            continue
        finally:
            time.sleep(0.06)
        if txt and "@" in txt:
            out[d] = txt.strip()
    return out


def bibtex_tidy(bib_path: str, drop_doi: bool = False) -> dict:
    """Run `bibtex-tidy` (npm CLI) in place on `bib_path`.

    DOI is RETAINED by default (the `--omit` list is abstract,keywords only);
    pass drop_doi=True to also omit the doi field, for a DOI-stripped .bib. All
    other flags are identical. Returns {ok, tidied, note}. When bibtex-tidy is
    not on PATH the file is left untouched and ok=False with a note: ask the
    user, or offer to install it as a persistent user tool
    (`pixi global install bibtex-tidy`)."""
    import shutil
    import subprocess

    exe = shutil.which("bibtex-tidy")
    if not exe:
        return {
            "ok": False,
            "tidied": False,
            "note": "bibtex-tidy not on PATH; left the .bib untidied (ask the user, or offer `pixi global install bibtex-tidy`)",
        }
    omit = "abstract,keywords,doi" if drop_doi else "abstract,keywords"
    cmd = [
        exe,
        bib_path,  # bibtex-tidy requires input file(s) BEFORE the options
        "--modify",
        f"--omit={omit}",
        "--curly",
        "--numeric",
        "--space=4",
        "--align=50",
        "--blank-lines",
        "--sort=year,author,type,publisher",
        "--duplicates=key,doi,citation",
        "--drop-all-caps",
        "--sort-fields",
        "--strip-comments",
        "--trailing-commas",
        "--remove-empty-fields",
    ]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "tidied": False, "note": f"bibtex-tidy failed: {e}"}
    if p.returncode != 0:
        return {"ok": False, "tidied": False, "note": f"bibtex-tidy exit {p.returncode}: {p.stderr.strip()[:300]}"}
    return {"ok": True, "tidied": True, "note": None}

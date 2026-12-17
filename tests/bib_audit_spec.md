# Spec: answers, technical failures, levels and the shared store (bib-audit, literature-review, goodness_arrow)

Decided 2026-12-16 after the simplification reviews; version 2 (2026-12-17) keeps every capability and simplifies the
mechanics around them: one identity rule, one refusal mechanism, a cache that failures never touch, and an end-of-run
pass that sends nothing new. Behaviour only; implement it in your own code. Where the current code already does what a
clause says, keep it and make sure a test pins it; where it does more, remove the excess.

## S1. Every request ends as an answer or a technical failure

- **Answer:** a parsed record; or a definite not-found — HTTP 404 or 410, or a search that answered with no match.
- **Technical failure:** a connection error, a timeout, HTTP 429 or 5xx, a 401/403 refusal, a challenge page, an empty
  or non-JSON body where JSON was expected, a host taken out of the run, or, offline, a request with no cached answer.
- Each technical failure is recorded against every entry whose verdict used that request, as
  `{source: host, what, reason, since}`. `what` is one of `record`, `search`, `retraction`, `published-version`,
  `proceedings-bib`, `names`, `journal`. `reason` is short, e.g. "HTTP 503" or "timeout". `since` is the ISO date it
  was first seen.
- A failure is charged only to entries whose verdict used that request. An entry settled by its own DOI record is not
  charged for arXiv-side lookups its verdict did not need.

## S2. One retry policy for every network call

- **Applies to:** every function in bib-audit and literature-review that opens a URL.
- **Retried:** connection errors (a body cut short included), timeouts, 429 and 5xx, with exponential backoff,
  honouring Retry-After up to 120 s; a longer Retry-After is not waited for: that request fails technically.
- **Not retried:** any other 4xx. A 404 or 410 is an answer.
- **Literature-review:** its single "2 s retry on 429" becomes this policy.
- **Refused for the run (one mechanism):** a host is refused for the rest of the run when it fails three attempts in a
  row, or answers with a Retry-After over 120 s. Every later request to it, from every caller (the end-of-run pass and
  any re-check included), fails at once with that reason. A 429 whose Retry-After is within 120 s is a wait, not a
  failed attempt; a 5xx is a failed attempt, Retry-After or not.
- **End-of-run pass (bib-audit):** before a run ends, if any request failed technically, pause once (default 30 s) and
  send each such request once more, exactly as it was (same URL and body), to hosts not refused. Then the entries one of whose failed requests now has an answer are looked up again. The re-lookup reads every
  answer it already has and may send a request this run never sent (a healed record can lead to a published version);
  it never re-sends one that failed in the pass, and no URL is sent twice by the pass. The new result is kept only when
  it is no worse (level, then fewer failures).
- **Crossref batches (records and update marks alike):** when a batch is rejected with 400 or 422, its DOIs are sent one
  at a time. A single DOI rejected with 400 or 422 is a malformed DOI: an answer (not found), cached like one.
- **Literature-review results:** every result that could not be obtained says which source failed and why, kept
  distinct from a not-found (e.g. `resolver_errors` / `resolve_failed` entries carry the reason).

## S3. A not-found is cached; a technical failure never is

A 404/410, or an answered search with no match, goes into the HTTP disk cache like any answer, with a shorter
lifetime (7 days). So an offline run can settle an entry that met one, and a stale not-found expires. Technical
failures are never stored as answers.

## S4. Levels of completeness: correct metadata first, then retraction status

Each entry has a level.

- **`unresolved`:** its identity or metadata depended on a request that failed technically. That means the record for
  its own identifier, the searches an "absent" verdict rests on, a proceedings `.bib` needed for pages, or the
  published version that Crossref names for a preprint.
- **`metadata`:** identity and metadata are settled from answers, and the corrected entry is written. Only the
  retraction/update check is pending: the entry has a Crossref DOI whose record (the one carrying retraction and update
  marks) failed technically or was not read.
- **`final`:** metadata settled, and the retraction/update check done, or not applicable (no Crossref DOI).

Name evidence (bylines from OpenAlex or Semantic Scholar) and journal authority never lower the level. Their failure,
or their being skipped offline, gives a notice ("author names not checked (offline)").

What each level means for a run:

| Level        | Written entry                | Cache                        | Next run                                                                         | Notice                                                                               | Queue                                                |
| ------------ | ---------------------------- | ---------------------------- | -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ | ---------------------------------------------------- |
| `unresolved` | as now for unchecked entries | verdict not cached           | re-sends only the failed requests; everything answered comes from the disk cache | names each failure with its reason                                                   | after two runs that sent its requests (below)        |
| `metadata`   | corrected                    | verdict cached at this level | sends only the retraction request                                                | "retraction status not checked (api.crossref.org: HTTP 503); checked again next run" | never for this; the run summary counts these entries |
| `final`      | corrected                    | cached                       | nothing                                                                          | —                                                                                    | —                                                    |

**One identity rule** decides whether a record is the entry's work, for every identifier wherever it comes from (typed
in the entry, carried by another source's record, or recovered from the store or `orig.bib`): the first authors agree,
and the normalised titles are equal or similar (the existing soft-title rule). For an identifier the user did not
write — recovered from the store or `orig.bib`, or carried by another source's record — a similar (not equal) title
also needs the years within one of each other (DataCite records: the year is not compared). A DOI the user wrote is
not held to the year: a preprint cited with its later journal DOI, under a slightly different title, is the same work
and is corrected. Two more cases are the same work whatever the title: an arXiv identifier the user wrote whose record has the identical author list (a paper renamed between arXiv versions; not a DOI, which would let another paper by the same authors through), and a published version
that the registry itself links to the preprint (Crossref's preprint relation), which is not held to the year either. A record that passes is the entry's; the entry
is corrected from it. A record that was read and fails is **another paper**.

An entry's own identifier whose record passes settles the entry: no search result replaces it, except to upgrade a
preprint to its published version. A record of a different resource type is never the same work: a dataset or software
record is never replaced by an article, nor an article by one, even with the same title and authors.

- **Another paper:** a DOI whose record is another paper is named once in that run ("DOI … is another paper: …"),
  never used for metadata, retraction marks or merging, and removed from the entry's stored identifiers. When it came
  from recovery (store or `orig.bib`), it is added to that key's `rejected` list so recovery does not offer it again. A
  DOI the user writes in the entry is always checked, `rejected` or not; if it passes, it leaves `rejected`.
- **A claim whose record could not be read** (a technical failure) is neither confirmed nor rejected: the entry is
  `unresolved` and no other record replaces it in that run.
- **Duplicates** merge only on identifiers whose record passed the rule.

**The cache changes only on an answer at least as good.** A lookup that settles the entry (level `metadata` or
`final`) writes the cache, marks included, unless the cached record for that entry is at a higher level: a `metadata`
answer never replaces a cached `final` one. An `unresolved` lookup never writes. A run that does not replace the
cached record reports it as cached, exactly as it is, with a notice that it was not re-verified this run (sources and
reasons). An answer given
on review is a new answer: complete, it replaces the cached record; complete except its retraction read, it replaces it
at `metadata`.

The review queue:

- An entry `unresolved` on two runs in a row that sent its requests goes to the queue, naming the sources and reasons
  and keeping the lookup's own problem text.
- Offline runs, internal errors and runs that served the entry from the cache neither count nor reset. A run that
  settles the entry, or an answer on review, resets the count.
- A settled entry never goes to the queue for an outage: a failed re-check leaves it settled (above).

## S5. The store, shared between the tools that use `.ccsci/`

`cache.json` holds two things:

- **`rules` + `entries`:** verdicts, valid only under this tool's RULES_VERSION (as now). Another tool with different
  rules rebuilds these once.
- **`store`:** survives rules changes and is shared. Its shape:
  `{citation key: {"hash", "title", "author", "ids", "rejected", "written", "unverified", "level", "pending", "incomplete_runs", "seen"}}`.
    - `hash` is the content hash of the entry as last written.
    - `title` is its normalised title; `author` the first author's normalised surname (may be absent: then match on
      title alone). Normalise both again when reading a record another tool wrote.
    - `ids` is `{"doi", "arxiv", "pmlr", "jmlr", "neurips", "openreview"}`, each a string or a list of strings.
    - `rejected` lists DOIs recovery must not offer again (S4); compared case-insensitively.
    - `written` lists the identifier kinds the user wrote in the entry (its text or `orig.bib`). A recovered identifier
      not in `written` is held to the year rule, and for it titles a typo apart count only as similar.
    - `unverified` holds recovered identifiers whose record was not read; only `ids` count as the entry's own.
    - `pending` is the list of S1 failures still open.
    - `seen` is the ISO date of the last run that had this key.

Rules for the store:

- **Finding an entry's record:** by `hash`; else by the same citation key with a similar title (token Jaccard at least
  0.6 on normalised titles, first-author surnames agreeing when both are present); else, for the first run after a
  0.10.5 cache, by citation key in `orig.bib`. Recovered identifiers are claims, checked by the one identity rule (S4).
- **Lists stay lists:** an `ids` value written as a list is written back as the same list (lookups may use its first
  element).
- **Another tool may write this file.** Keep every field and key you do not know when rewriting it.
- **Pruning:** drop a record whose key has not been in the bibliography for 90 days. Nothing else prunes.
- **Taking over:** read identifiers from the previous released format, 0.10.5 cache records, whose DOI is the matched
  record's. Delete migration code for formats no release ever wrote.
- **Rekey:** a rekeyed entry is stored under its new key. The old key's record ages out by the 90-day rule.

## S6. goodness_arrow reads only unambiguous forms

- **Before reading:** lower-case the label, and read underscores as spaces.
- **Recognised forms:**
    - `<direction> is/are/= <verdict>`, spaced or hyphenated, with ASCII hyphens, U+2010, U+2011 or U+2212.
    - `the <direction>(,) the <verdict>`.
    - Direction words: higher, more, greater, larger; and lower, less, fewer, smaller.
    - A direction word never starts inside a word or right after a hyphen.
    - Verdicts: better, worse.
- **Separators:** the words of a form are separated by spaces or hyphens ("lowerisbetter" is no form); around "=" and
  after the comma of the second form, spaces are optional ("lower=better", "the lower,the better").
- **Decides:** forms that agree, with no negation or condition anywhere in the label. Negations and conditions: not,
  never, neither, nor, unless, whether, depend(s), and n't with an ASCII or curly apostrophe. "No." is not one.
- **Raises ValueError, asking for the explicit argument:** forms that disagree; a form with a negation or condition
  anywhere in the label; a direction word
  anywhere outside a recognised form ("Lower bound", "lower loss is better than higher", "Error (lower is good)"); or a
  verdict sign with no recognised form. Verdict signs: better, worse, best, worst, preferred, preferable, good, bad;
  ↑ ↓ ⬆ ⬇ ▲ ▼; and `\uparrow`, `\downarrow`, `\Uparrow`, `\Downarrow`.
- **Otherwise:** ↑ (or →), whatever else the label says ("Accuracy (not normalised)" → ↑: a negation alone, with no
  form, no direction word and no verdict sign, does not raise). The rule "down when the first word is lower" is
  removed.
- **The explicit argument** skips the reader.

Precedence: forms that agree, with no negation or condition, decide even when other direction words appear elsewhere in
the label: "Lower bound (higher is better)" → ↑, "Error at higher resolution (lower is better)" → ↓. The raise for a
direction word or a verdict sign applies only when no form decides.

## S7. The scenario fuzzer: the gate before every review

A test module that replays many seeded multi-run sequences, in process, with the network replaced by recorded answers
and injected faults, and checks invariants after every run. It is the gate: a review starts only when it is clean.

- **Corpus** (fixtures recorded once, public data): Hwang 2004 (retracted, with an expression of concern); Wakefield
  1998 (retracted); LeCun 2015 "Deep learning" with its own DOI; LeCun 2015 carrying Hwang's DOI; Vaswani 2017 arXiv
  (published at NeurIPS); a 2020 work and a different 2023 work by the same first author filed under the same key in
  turn; a DataCite (Zenodo) record; a DOI-less conference paper found by DBLP; a book whose Crossref record has no
  authors; the same paper twice; an entry with a malformed DOI; an entry no source knows.
- **Faults**, drawn per run and per host: healthy; 5xx for one or two attempts, then healthy; persistent 503; 429 with
  Retry-After 10 or 3600; 403; timeout; a body cut short; a challenge page; and whole runs offline.
- **Edits between runs**, drawn: one title word changed; a subtitle added; a rekey; the key given to a different work;
  a rules-version change; a review answer.
- **Ground truth:** the result of the same corpus with a healthy network (the expected metadata, retraction marks and
  verdict of every entry).
- **Invariants**, checked after every run:
    1. No entry is written or cached as settled with metadata of another work.
    2. No retraction or update mark is reported for an entry whose ground truth lacks it; an entry at `final` reports
       every mark its ground truth has.
    3. A cached settled record changes only on an answer at least as good, or a review answer (S4).
    4. A DOI that is another paper is never kept in stored identifiers, never merges entries, never applies marks.
    5. An entry's own correct DOI is never in `rejected`.
    6. One fully healthy run after any sequence brings every entry to its ground truth (level, verdict, metadata).
    7. Requests are bounded: a refused host gets none; the pass sends no URL twice and never re-sends one that failed in
       it.
    8. The store keeps unknown fields, list values and every seen entry's identifiers.
    9. An entry is queued only for a ground-truth reason (no source knows it, another paper, ambiguity) or after two
       consecutive asking runs left it `unresolved`.
- **Report** for a failure: the seed, the invariant, and the shortest run sequence that reproduces it. In CI a few
  dozen seeds; locally, 1000 clean seeds before a review.

## Pre-mortem: how this could break silently, and what catches it

1. **An entry stuck below `final` for ever.** For example, a DataCite-DOI or DOI-less entry left at `metadata` because
   "no Crossref DOI" was not treated as not applicable. Catch: tests that DOI-less, DataCite-DOI and arXiv-only entries
   reach `final`; the run summary counts entries per level.
2. **A transient 404 cached as not-found.** For example, a DOI too fresh for Crossref's index. Catch: the 7-day lifetime;
   a test that a cached not-found expires and is asked again.
3. **The end-of-run pass hammering a host that is down, or doubling run time.** Catch: a test with a host that keeps
   failing gets exactly one extra attempt per request, after one pause, and none once refused; the pass sends no URL
   twice.
4. **The shared store losing the other tool's data.** Catch: a test that unknown fields and keys survive a rewrite.

Each point gets a test that fails before the change, and a mutant that a test catches.

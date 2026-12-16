# ccsci

Research and scientific-computing building blocks from [Claude Science](https://claude.com/product/claude-science),
adapted to run on **stock Claude Code** — every `host.*` runtime dependency swapped for a
standard Claude Code tool (`Agent` / `Read` / `Write` / `Bash` / env-var) or plain prose.

Designed for researchers: read the literature without fabricating citations, navigate big PDFs,
draw publication-grade figures, and hand heavy computation to a dedicated specialist agent.

## Install

From any Claude Code session:

```
/plugin marketplace add emaballarin/ccplugins
/plugin install ccsci@ccplugins
```

After installation, seven skills are available under the `ccsci` namespace and two subagents
(`computational-scientist`, `deep-researcher`) become delegatable.

## Setup

Nothing is required to _install_ the plugin. Set what the skills you actually use need:

**Environment variables**

- **`LITREVIEW_CONTACT_EMAIL`** — a real address **you own**, sent in the User-Agent for
  the Crossref / doi.org **"polite pool"** (faster, more reliable lookups). Unset, no
  `mailto:` is sent at all and those requests go out anonymously — which is the correct
  fallback: the polite pool exists so an operator can be contacted about their traffic, so
  a placeholder identifies nobody and is worse than sending nothing. `literature-review`
  reads it directly.
    ```bash
    export LITREVIEW_CONTACT_EMAIL="you@example.org"
    ```
- **`OPENALEX_API_KEY`** — optional; raises OpenAlex's per-request rate budget. Without it,
  OpenAlex calls still work unauthenticated (subject to shared limits). `literature-review`
  reads it directly.
    ```bash
    export OPENALEX_API_KEY="…"
    ```
- **`S2_API_KEY`** — optional; `literature-review` asks Semantic Scholar only when it is set
  (keyless calls are refused with HTTP 429), and `bib-audit` uses it too.

Put these in your shell profile (or a per-project `.envrc`) so every session picks them up.

**Python 3.14+ is required** for the bundled kernels — the marketplace's
declared floor, not an incidental version.

**What the skills need.** The skills install nothing themselves: they run the Python at hand
(`direnv exec . python3` in a project with an `.envrc`, otherwise `python3`), and when a package or
tool is missing they name it and ask.

| For                                                    | Needs                                                                                                                                                                      |
| ------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `literature-review` (`.bib` export)                    | `bibtex-tidy` (npm)                                                                                                                                                        |
| `bib-audit`                                            | `bibtex-tidy`; a TeX distribution (`bibtex`, `biber`) for the validation step; optional keys `S2_API_KEY`, `OPENALEX_API_KEY`, `OPENREVIEW_USERNAME`/`OPENREVIEW_PASSWORD` |
| `pdf-explore`                                          | Python packages `pypdfium2` and `pillow`, plus `pdfplumber` for tables                                                                                                     |
| `figure-style` / `figure-composer` / `paper-narrative` | Python packages `matplotlib` and `pillow`                                                                                                                                  |
| `paper-review` (offline PDF export only)               | `pandoc` or the `markdown` package, plus `wkhtmltopdf` or the `weasyprint` package                                                                                         |

## Skills

| Skill                 | When                                                             | What it does                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | External deps                                                                                                                          |
| --------------------- | ---------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| **literature-review** | "find the seminal paper for X", a full review, grounding a claim | Retrieve → verify → synthesise scientific literature with **no fabricated DOIs**. All-STEM (arXiv / DBLP / Semantic Scholar / alphaXiv first-class, plus OpenAlex / Crossref / PubMed); walks the citation graph; flags superseded / withdrawn / **refuted** work; ends with a resolve-published → dedupe → `.bib` → `bibtex-tidy` export. DOI kept everywhere by default.                                                                                                                                                                                                                                                                          | `bibtex-tidy` (npm); optional `OPENALEX_API_KEY`; `LITREVIEW_CONTACT_EMAIL` (Crossref polite pool — set your own, see [Setup](#setup)) |
| **bib-audit**         | auditing, cleaning or rekeying an existing `.bib`                | Verify every entry against one routed source (Crossref and DataCite-for-arXiv in batches, NeurIPS / PMLR / JMLR indices, OpenReview and its DBLP mirror); correct wrong or **fabricated** metadata; replace preprints with the **version of record**; merge duplicates; strip DOIs, URLs and abstracts; rekey to `<Surname><Year><FirstContentWord>` and migrate `\cite{}` keys; tidy and validate. Re-runs look up only new or edited entries; what no source settles goes to a review queue the agent researches.                                                                                                                                 | `bibtex-tidy` (npm); `bibtex` / `biber` optional; `LITREVIEW_CONTACT_EMAIL` optional                                                   |
| **pdf-explore**       | an answer needs content from more than one place in a PDF        | Parse a PDF **once**, then read pages as persistent text (`pdf_pages`), build a TOC (`pdf_outline`), or fan whole-doc relevance scans / per-page maps / structured extraction out over **subagents** so the pages never fill your own context. **Tables** via `pdf_tables` (deterministic, page provenance, full table → CSV); **figures** via `pdf_images` (embedded rasters at native resolution) with `pdf_pages(mode="image")` → `pdf_crop` as the vector fallback.                                                                                                                                                                             | `pypdfium2`, `pillow` (pip); `pdfplumber` for tables                                                                                   |
| **figure-style**      | before a figure that ships (not EDA / sanity plots)              | Publication-figure **correctness** checklist (data fidelity, label economy, colour threading, render-then-verify) plus a matplotlib helper kernel (`apply_figure_style`, palettes, panel letters, per-panel crop QA).                                                                                                                                                                                                                                                                                                                                                                                                                               | matplotlib                                                                                                                             |
| **figure-composer**   | building one multi-panel figure from a claim + data              | Outline (12-col grid) → one subagent per panel (each loads `figure-style`) → tile + letter → adversarial composite review → regen, ≤3 rounds.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | matplotlib, pillow                                                                                                                     |
| **paper-narrative**   | judging / reshaping the story a paper's figures tell             | Handling-editor review of the whole figure deck; converts the verdict into concrete moves and feeds a revised Fig-1 claim into `figure-composer`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | matplotlib, pillow                                                                                                                     |
| **paper-review**      | reviewing a paper for a venue, PDF and review form in hand       | User-invoked (`/ccsci:paper-review`): Claude is the **second reader** of a review the reviewer writes. Frame venue + rubric → read the whole paper → test the reviewer's impression against the text → arc, claim ledger, line-anchored findings (line ref **and** quoted phrase), missing list, decisive experiment → argue both rubric boundaries → constrain and error-check the summary, title and review, in that order. Literature counts only once its primary source is checked; until then it is `unverified` and kept in view. Review prose from Claude only on "draft it". In-chat by default; context dump and A4 PDF notes on request. | `pandoc` or `markdown`, plus `wkhtmltopdf` or `weasyprint` (PDF export only)                                                           |

## Agents

**computational-scientist** — a delegatable scientific-computing specialist, distilled from the
Claude Science OPERON persona: produce artifacts (not just answers), work in a lab-notebook /
methods register, read the docs before coding, compute-don't-confabulate, and ground capability
claims in what's actually installed. It runs a compute task in its own context, writes real output
files, and returns a structured summary with paths.

It is the **compute half** of a pair with the [`deep-researcher`](https://github.com/emaballarin/ccplugins)
agent — one researches, one computes. `deep-researcher` supplies the DOI-grounded synthesis that
`literature-review` provides the machinery for; `computational-scientist` loads `figure-style` for
any plot and `pdf-explore` when PDFs are in play. The plugin ships **both** agents; `deep-researcher`
is bundled in a **mindfunnel-optional** form — it reads project files (`SOUL.md` / `USER.md` /
`PROJECT.md`) only if present and mentions `/mf:dump` merely as one optional memory-consolidation
cycle, so it works standalone.

## How this relates to what already ships with Claude Code

- **Not re-shipped** — `skill-creator` and `product-self-knowledge` are omitted: both are already
  covered by skills that ship upstream in Claude Code (`skill-creator`, `claude-api`).
- **Adjacent, not duplicate** — `figure-style` complements the upstream `dataviz` skill
  (correctness invariants vs. chart-design system); `literature-review` complements a
  `deep-research`-style agent (DOI-grounded scholarly synthesis vs. general web research).
- **Retired** — `canvas-design`, `doc-coauthoring` and `web-artifacts-builder` were carried here
  while Claude Code lacked them; Anthropic now ships them as `anthropic-skills`.
- **Original** — `paper-review` derives from no upstream skill; it captures a human-driven review workflow and ships user-invoked (interaction-mode, whole-session blast radius).
- **Deferred** — the remote-compute skills (`remote-compute-ssh`, `compute-env-setup`) are a later pass.

## Provenance & license

Adapted from the Claude Science skills (Apache-2.0, © Anthropic PBC). The adaptations and the new agents
(`computational-scientist`, and the mindfunnel-optional `deep-researcher`) are © Emanuele Ballarin.
Ships under **Apache-2.0** — see [`LICENSE`](LICENSE), and [`NOTICE`](NOTICE) for what is verbatim,
what is adapted, and what is original.

## Links

- Marketplace: [emaballarin/ccplugins](https://github.com/emaballarin/ccplugins)
- Changelog: [CHANGELOG.md](CHANGELOG.md)

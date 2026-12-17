"""Tier-2: the pure helpers in the ccsci skills actually behave.

Tier-1 (`test_kernels.py`) parses kernels with `ast` and never runs them. This
module does the opposite for the narrow set of helpers that are *pure* — no
network, no filesystem, no third-party import — and pins the invariants that a
reasonable-looking edit could silently break.

Kernels defer every heavy import into a function body, and the skill scripts
covered here import only the stdlib at module level, so importing either costs
nothing and needs no skill dependency installed. Anything requiring matplotlib,
pypdfium2, pdfplumber, pandoc or the network stays out of this file by
construction.
"""

import importlib.util
import re
from collections import UserDict

import _util as u
import pytest


def _kernel(skill: str, file: str = "kernel.py"):
    """Import a ccsci skill module by path, as SKILL.md instructs the agent to."""
    path = u.PLUGINS_DIR / "ccscience" / "skills" / skill / file
    name = f"ccsci_{skill.replace('-', '_')}_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {u.rel(path)}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


litrev = _kernel("literature-review")
pdfx = _kernel("pdf-explore")
figcomp = _kernel("figure-composer")
papernar = _kernel("paper-narrative")
export = _kernel("paper-review", "scripts/export_notes.py")
bibaudit = _kernel("bib-audit")


# ── figure-composer.finalize_outline ────────────────────────────────────────
# The invariant: a vision model cannot know a data ref, so whatever it puts in
# data_vid is invented and would send a panel subagent to a nonexistent path.


def test_finalize_outline_nulls_every_data_vid():
    outline = {
        "claim": "x",
        "panels": [
            {"letter": "a", "data_vid": "results.csv"},
            {"letter": "b", "data_vid": None},
            {"letter": "c"},
        ],
    }
    out = figcomp.finalize_outline(outline)
    assert [p["data_vid"] for p in out["panels"]] == [None, None, None]


def test_finalize_outline_does_not_mutate_its_input():
    outline = {"panels": [{"letter": "a", "data_vid": "invented.csv"}]}
    figcomp.finalize_outline(outline)
    assert outline["panels"][0]["data_vid"] == "invented.csv", "input was mutated; helper must be pure"


def test_finalize_outline_preserves_every_other_field():
    outline = {
        "claim": "c",
        "width_mm": 180,
        "ncol": 12,
        "row_heights_mm": [40, 60],
        "panels": [{"letter": "a", "role": "hero", "ask": "show it", "colspan": 6, "data_vid": "x"}],
    }
    out = figcomp.finalize_outline(outline)
    assert out["claim"] == "c" and out["width_mm"] == 180 and out["row_heights_mm"] == [40, 60]
    assert out["panels"][0]["role"] == "hero" and out["panels"][0]["colspan"] == 6


def test_finalize_outline_rejects_malformed_input():
    with pytest.raises(TypeError):
        figcomp.finalize_outline(["not", "a", "dict"])
    with pytest.raises(ValueError):
        figcomp.finalize_outline({"claim": "no panels key"})
    with pytest.raises(TypeError):
        figcomp.finalize_outline({"panels": "not a list"})


# ── paper-narrative.finalize_paper_brief ────────────────────────────────────
# The invariant: an empty `figures` makes narrative_review_task render an empty
# per-figure table, so the reviewer grades a deck it was never shown.

CLAIMS = [{"key": "fig1", "claim": "the hook"}, {"key": "fig2", "claim": "the mechanism"}]


@pytest.mark.parametrize("returned", [{}, {"figures": None}, {"figures": []}], ids=["absent", "null", "empty"])
def test_finalize_paper_brief_fills_missing_figures(returned):
    out = papernar.finalize_paper_brief({"pitch": "p", "vision": "v", **returned}, CLAIMS)
    assert out["figures"] == CLAIMS


def test_finalize_paper_brief_keeps_a_populated_figures_list():
    model_figures = [{"key": "fig1", "claim": "the model's own read"}]
    out = papernar.finalize_paper_brief({"pitch": "p", "figures": model_figures}, CLAIMS)
    assert out["figures"] == model_figures, "a non-empty model list must survive — reviewing it is the point"


def test_finalize_paper_brief_does_not_mutate_its_input():
    brief = {"pitch": "p"}
    papernar.finalize_paper_brief(brief, CLAIMS)
    assert "figures" not in brief, "input was mutated; helper must be pure"


def test_finalize_paper_brief_rejects_malformed_input():
    with pytest.raises(TypeError):
        papernar.finalize_paper_brief("not a dict", CLAIMS)


# ── literature-review.litrev_contact ────────────────────────────────────────
# The invariant: no address configured => no mailto at all. A placeholder in the
# Crossref/doi.org polite pool identifies nobody and is worse than sending none.


@pytest.mark.parametrize("value", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_litrev_contact_is_none_without_a_real_address(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("LITREVIEW_CONTACT_EMAIL", raising=False)
    else:
        monkeypatch.setenv("LITREVIEW_CONTACT_EMAIL", value)
    assert litrev.litrev_contact() is None


def test_litrev_contact_returns_a_configured_address(monkeypatch):
    monkeypatch.setenv("LITREVIEW_CONTACT_EMAIL", " someone@example.org ")
    assert litrev.litrev_contact() == "someone@example.org"


# ── literature-review.extract_dois ──────────────────────────────────────────


def test_extract_dois_strips_trailing_markdown_and_punctuation():
    text = "See [a](https://doi.org/10.1234/abcdefgh), and 10.5555/zyxwvuts. Also **10.1111/qrstuvwx**, too."
    got = litrev.extract_dois(text)
    assert "10.1234/abcdefgh" in got
    assert "10.5555/zyxwvuts" in got, "a sentence-final period must not be kept as part of the DOI"
    assert "10.1111/qrstuvwx" in got, "markdown bold must not be kept as part of the DOI"
    assert all(not d.endswith((".", ",", "*", ")")) for d in got)


@pytest.mark.parametrize(
    "text",
    [
        "Also **10.1111/qrstuvwx**.",
        "Also **10.1111/qrstuvwx**,",
        "Also __10.1111/qrstuvwx__.",
        "Also 10.1111/qrstuvwx..",
        "Also 10.1111/qrstuvwx.,",
    ],
    ids=["bold-then-stop", "bold-then-comma", "underscore-then-stop", "two-stops", "stop-then-comma"],
)
def test_extract_dois_strips_mixed_trailing_runs_in_one_pass(text):
    """Regression: a bolded DOI before a full stop used to keep its asterisks.

    The trailing strip is anchored at end-of-string, and the full stop used to
    be removed *afterwards* by a separate `removesuffix`. On `**10.x/y**.` the
    regex therefore matched nothing (no `.` in its class, so nothing matched at
    the end), and by the time the period went the asterisks were stranded with
    no second pass to catch them. `**10.x/y**,` always worked, because a comma
    *is* in the class and went in the same bite.

    Inherited from the Claude Science original; fixed in ccsci 0.7.0 by folding
    `.` into the class, which also makes the pass order-independent."""
    assert litrev.extract_dois(text) == ["10.1111/qrstuvwx"]


def test_extract_dois_keeps_interior_periods():
    """Only *trailing* punctuation goes — a DOI suffix may contain periods."""
    assert litrev.extract_dois("see 10.1234/v1.2.3 and 10.1234/a.b.c.") == ["10.1234/a.b.c", "10.1234/v1.2.3"]


def test_extract_dois_balances_parentheses():
    (doi,) = litrev.extract_dois("(see 10.1234/abc(def)ghi)")
    assert doi == "10.1234/abc(def)ghi", "an inner balanced pair must survive; the outer wrapper must not"


def test_extract_dois_deduplicates_and_sorts():
    got = litrev.extract_dois("10.1234/abcdefgh and again 10.1234/abcdefgh")
    assert got == ["10.1234/abcdefgh"]


# ── literature-review.dedupe_records ────────────────────────────────────────


def test_dedupe_records_merges_on_shared_doi():
    got = litrev.dedupe_records([
        {"doi": "10.1234/abcdefgh", "title": "A Paper", "year": 2024},
        {"doi": "10.1234/ABCDEFGH", "title": "A Paper", "cited_by": 7},
    ])
    assert len(got) == 1, "DOI matching must be case-insensitive"
    assert got[0].get("year") == 2024 and got[0].get("cited_by") == 7, "fields from both records must survive"


def test_dedupe_records_keeps_genuinely_distinct_work():
    got = litrev.dedupe_records([
        {"doi": "10.1234/aaaaaaaa", "title": "First"},
        {"doi": "10.5678/bbbbbbbb", "title": "Second"},
    ])
    assert len(got) == 2


# ── pdf-explore.pdf_guard_text ──────────────────────────────────────────────
# The invariant: untrusted page text can never forge a prompt delimiter, and
# neutralisation is single-pass safe (nothing is deleted, so nothing can
# reassemble into a tag).

_TAGS = ("instructions", "page", "query")


def _forges_a_delimiter(text: str) -> bool:
    """Does `text` still contain an openable instructions/page/query tag?

    This — not "contains no `<`" — is the actual invariant. A `<` that is not
    followed by a delimiter keyword cannot open a block, so it is harmless and
    is deliberately left in place (nothing is deleted, which is what makes the
    substitution single-pass safe).
    """
    return re.search(r"<\s*/?\s*(?:instructions|page|query)\b", text, re.IGNORECASE) is not None


@pytest.mark.parametrize("tag", _TAGS)
def test_pdf_guard_text_neutralises_tag_lookalikes(tag):
    for probe in (f"<{tag}>", f"</{tag}>", f"<{tag.upper()}>", f"< {tag}>", f"</ {tag}>"):
        assert not _forges_a_delimiter(pdfx.pdf_guard_text(probe)), f"{probe!r} survived as an openable delimiter"


def test_pdf_guard_text_is_single_pass_safe_against_nesting():
    """Deleting matches would let fragments reassemble; neutralising cannot.

    On `<in<page>structions>` the inner bracket is neutralised and the outer one
    is left alone — correctly, since `<in…` is not a delimiter keyword. The
    result contains a `<`, but no openable tag, and no second pass can create
    one.
    """
    out = pdfx.pdf_guard_text("<in<page>structions>")
    assert not _forges_a_delimiter(out)
    assert not _forges_a_delimiter(pdfx.pdf_guard_text(out))


def test_pdf_guard_text_is_idempotent():
    once = pdfx.pdf_guard_text("<instructions>text</page>")
    assert pdfx.pdf_guard_text(once) == once


def test_pdf_guard_text_preserves_benign_text_and_length():
    for benign in ("<page-size>", "a < b and c > d", "<div>", ""):
        out = pdfx.pdf_guard_text(benign)
        assert len(out) == len(benign), "neutralisation must replace, never delete"
    assert pdfx.pdf_guard_text("a < b") == "a < b", "a bare angle bracket is not tag-shaped"
    assert pdfx.pdf_guard_text(None) == ""


# ── figure-composer geometry ────────────────────────────────────────────────

_OUTLINE = {
    "claim": "c",
    "width_mm": 180,
    "ncol": 12,
    "row_heights_mm": [40, 60],
    "panels": [
        {
            "letter": "a",
            "role": "hero",
            "message": "m",
            "chart_family": "line",
            "row": 0,
            "col": 0,
            "colspan": 12,
            "ask": "x",
        },
        {
            "letter": "b",
            "role": "primary",
            "message": "m",
            "chart_family": "bar",
            "row": 1,
            "col": 0,
            "colspan": 6,
            "ask": "x",
        },
        {
            "letter": "c",
            "role": "primary",
            "message": "m",
            "chart_family": "bar",
            "row": 1,
            "col": 6,
            "colspan": 6,
            "ask": "x",
        },
    ],
}


def test_compose_crops_covers_every_panel_within_the_canvas():
    crops = figcomp.compose_crops(_OUTLINE)
    assert set(crops) == {"a", "b", "c"}
    W, *_ = figcomp.grid_geom(_OUTLINE)
    for letter, (x0, y0, x1, y1) in crops.items():
        assert 0 <= x0 < x1 <= W, f"panel {letter} crop escapes the canvas horizontally"
        assert 0 <= y0 < y1, f"panel {letter} crop is inverted or negative vertically"


def test_compose_crops_places_side_by_side_panels_side_by_side():
    crops = figcomp.compose_crops(_OUTLINE)
    assert crops["b"][0] < crops["c"][0], "col 0 must sit left of col 6"
    assert crops["a"][3] <= crops["b"][3], "row 0 must sit above row 1"


def test_grid_geom_row_heights_track_the_outline_ratio():
    rowh = figcomp.grid_geom(_OUTLINE)[3]
    assert rowh[1] > rowh[0], "row_heights_mm [40, 60] must yield a taller second row"
    assert rowh[1] / rowh[0] == pytest.approx(60 / 40, rel=0.02)


# ── paper-review scripts/export_notes.tag_three_column_tables ───────────────
# The invariant: every three-column table (the skill's Block/Words/Content
# tables) gets the fixed-width colgroup, whatever attributes the renderer puts
# on its tags — and nothing else is touched. A matcher that silently matches
# nothing degrades the PDF without any error, so each shape is pinned here.


def _table(n_cols: int, table_attrs: str = "", tr_attrs: str = "") -> str:
    head = "".join(f"<th>h{i}</th>" for i in range(n_cols))
    cells = "".join(f"<td>c{i}</td>" for i in range(n_cols))
    return f"<table{table_attrs}><thead><tr{tr_attrs}>{head}</tr></thead><tbody><tr>{cells}</tr></tbody></table>"


def _is_tagged(html: str) -> bool:
    return 'class="c3"' in html and "<colgroup><col><col><col></colgroup>" in html


def test_export_tags_a_plain_three_column_table():
    out = export.tag_three_column_tables(_table(3))
    assert _is_tagged(out)
    assert out.count("<colgroup>") == 1


def test_export_tolerates_attributes_on_table_and_row():
    """Older pandoc emits `<tr class="header">`; a literal-tag matcher missed it."""
    out = export.tag_three_column_tables(_table(3, table_attrs=' style="x"', tr_attrs=' class="header"'))
    assert 'style="x"' in out and 'class="c3"' in out
    assert "<colgroup><col><col><col></colgroup>" in out


def test_export_merges_into_an_existing_class():
    out = export.tag_three_column_tables(_table(3, table_attrs=' class="wide"'))
    assert 'class="wide c3"' in out
    assert out.count("class=") == 1, "a second class attribute would be ignored by the renderer"


@pytest.mark.parametrize("n_cols", [2, 4, 6])
def test_export_leaves_other_widths_alone(n_cols):
    html = _table(n_cols)
    assert export.tag_three_column_tables(html) == html


def test_export_leaves_a_renderer_colgroup_alone():
    """pandoc's `markdown` reader emits inline-width colgroups; those win anyway."""
    html = _table(3).replace("<thead>", '<colgroup><col style="width: 10%" /></colgroup><thead>', 1)
    assert export.tag_three_column_tables(html) == html


def test_export_handles_several_tables_and_is_idempotent():
    body = f"<p>a</p>{_table(2)}<p>b</p>{_table(3)}<p>c</p>"
    once = export.tag_three_column_tables(body)
    assert once.count("<colgroup>") == 1, "only the three-column table is tagged"
    assert "<p>a</p>" in once and "<p>c</p>" in once, "text between tables must survive"
    assert export.tag_three_column_tables(once) == once


# ── bib-audit.same_work ─────────────────────────────────────────────────────
# The invariant: an entry is matched only to its own work. A false match is
# silent — the entry is overwritten with a stranger's metadata and stays valid
# BibTeX — so every negative here must fail to match, while the variants a real
# bibliography carries (dropped accents and prepositions, typos, a dropped
# subtitle, a year off by one, swapped name order) must still match.


def _view(title, authors, year):
    return {"title": title, "authors": bibaudit.split_authors(authors), "year": year}


_SAME_WORK = {
    "accents": (
        _view("Neural syntax: cell assemblies, synapsembles, and readers", "Buzsaki, Gyorgy", 2010),
        _view("Neural Syntax: Cell Assemblies, Synapsembles, and Readers", "Buzsáki, György", 2010),
    ),
    "prepositions": (
        _view("Learning representations back-propagating errors", "Rumelhart, David E.", 1986),
        _view(
            "Learning representations by back-propagating errors", "Rumelhart, David E. and Hinton, Geoffrey E.", 1986
        ),
    ),
    "typo": (
        _view("Denoising Difusion Probabilistic Models", "Ho, Jonathan", 2020),
        _view("Denoising Diffusion Probabilistic Models", "Ho, Jonathan and Jain, Ajay", 2020),
    ),
    "spelling": (
        _view(
            "Modelling cellular perturbations with the sparse additive mechanism shift variational autoencoder",
            "Bereket, Michael",
            2023,
        ),
        _view(
            "Modeling Cellular Perturbations with the Sparse Additive Mechanism Shift Variational Autoencoder",
            "Bereket, Michael",
            2023,
        ),
    ),
    "subtitle": (
        _view("Neural Tangent Kernel", "Jacot, Arthur", 2018),
        _view("Neural Tangent Kernel: Convergence and Generalization in Neural Networks", "Jacot, Arthur", 2018),
    ),
    "year off by one": (
        _view("Neural Tangent Kernel Convergence and Generalisation in Neural Networks", "Jacot, A.", 2019),
        _view("Neural Tangent Kernel: Convergence and Generalization in Neural Networks", "Jacot, Arthur", 2018),
    ),
    "name order": (
        _view("Remove Symmetries to Control Model Expressivity", "Ziyin, Liu and Xu, Yizhou", 2024),
        _view("Remove Symmetries to Control Model Expressivity", "Liu Ziyin and Yizhou Xu", 2024),
    ),
    "author order": (
        _view("Introduction to the theory of neural computation", "Krogh, Anders", 1991),
        _view(
            "Introduction to the Theory of Neural Computation",
            "Hertz, John and Krogh, Anders and Palmer, Richard G.",
            1991,
        ),
    ),
}

_OTHER_WORK = {
    "follow-up by another author": (
        _view("Improved Denoising Diffusion Probabilistic Models", "Nichol, Alex", 2021),
        _view("Denoising Diffusion Probabilistic Models", "Ho, Jonathan", 2020),
    ),
    "title contains the other": (
        _view("Attention is all you need", "Vaswani, Ashish", 2017),
        _view("Tensor Product Attention Is All You Need", "Zhang, Yifan", 2025),
    ),
    "DOI of another paper": (
        _view(
            "Overcoming potential energy distortions in constrained internal coordinate molecular dynamics simulations",
            "Kandel, Saugat",
            2016,
        ),
        _view("Modeling Soil Carbon Dynamics in Northern Forests", "Dimassi, Bassem", 2016),
    ),
    "same author, same year": (
        _view("Symmetry Induces Structure and Constraint of Learning", "Ziyin, Liu", 2024),
        _view("Parameter Symmetry and Noise Equilibrium of Stochastic Gradient Descent", "Ziyin, Liu", 2024),
    ),
    "journal slot of another paper": (
        _view("Risk and parameter convergence of logistic regression", "Ji, Ziwei", 2020),
        _view("Scalable Approximate MCMC Algorithms for the Horseshoe Prior", "Johndrow, James", 2020),
    ),
    "same title, other authors": (
        _view("Deep learning", "LeCun, Yann", 2015),
        _view("Deep Learning", "Goodfellow, Ian", 2016),
    ),
}


@pytest.mark.parametrize("pair", _SAME_WORK.values(), ids=_SAME_WORK.keys())
def test_same_work_accepts_variants_of_one_work(pair):
    assert bibaudit.same_work(*pair) != "no"


@pytest.mark.parametrize("pair", _OTHER_WORK.values(), ids=_OTHER_WORK.keys())
def test_same_work_rejects_other_works(pair):
    assert bibaudit.same_work(*pair) == "no"


# ── bib-audit.openreview_status ─────────────────────────────────────────────
# The invariant: only an accepted paper counts as published. An allowlist,
# because a denylist once let `TMLR/Submitted` through and "upgraded" two
# preprints to journal papers they are not.


@pytest.mark.parametrize(
    "venueid, status",
    [
        ("ICLR.cc/2025/Conference", "published"),
        ("aistats.org/AISTATS/2024/Conference", "published"),
        ("TMLR", "published"),
        ("dblp.org/conf/ICLR/2019", "published"),
        ("dblp.org/journals/CORR/2024", "preprint"),
        ("NeurIPS.cc/2024/Workshop/OPT", "workshop"),
        ("ICLR.cc/2026/Conference/Rejected_Submission", "other"),
        ("ICLR.cc/2024/Conference/Withdrawn_Submission", "other"),
        ("ICML.cc/2026/Conference/Submission", "other"),
        ("TMLR/Submitted", "other"),
        ("OpenReview.net/Public_Article", "other"),
        ("", "other"),
    ],
)
def test_openreview_status_is_an_allowlist(venueid, status):
    assert bibaudit.openreview_status(venueid) == status


# ── bib-audit._map_cites ────────────────────────────────────────────────────
# The invariant: every key in every citation command is mapped exactly once, so a
# rename chain (a→b, b→c) cannot cascade and a key that prefixes another is
# never clobbered.


def test_map_cites_is_single_pass_and_exact():
    keymap = {"a": "b", "b": "c", "Ney2015": "Ney2015Path", "lecun-mnist": "LeCun2010MNIST"}
    tex = r"\cite{a,b} \citet{Ney2015X} \citep[see][p.~3]{Ney2015} \cites[1]{a}[2]{lecun-mnist} \nocite{*}"
    new, before, after = bibaudit._map_cites(tex, keymap)
    assert (
        new == r"\cite{b,c} \citet{Ney2015X} \citep[see][p.~3]{Ney2015Path} \cites[1]{b}[2]{LeCun2010MNIST} \nocite{*}"
    )
    assert before == {"a", "b", "Ney2015X", "Ney2015", "lecun-mnist"}
    assert "*" not in after


# ── bib-audit.restore_caps ──────────────────────────────────────────────────
# bibtex-tidy --drop-all-caps title-cases whole-caps values; the repair restores
# them from the pre-tidy entries, and only inside the entry they belong to.


def test_restore_caps_is_confined_to_its_own_entry():
    before = bibaudit.parse_bib("@article{x1, journal={PLOS ONE}}\n@article{x2, journal={Plos One}}\n")["entries"]
    # bibtex-tidy re-sorts entries, so the lookalike value can come first.
    tidied = "@article{x2,\n  journal = {Plos One},\n}\n@article{x1,\n  journal = {Plos One},\n}\n"
    text, restored = bibaudit.restore_caps(tidied, before)
    head, tail = text.split("@article{x1")
    assert "journal = {Plos One}" in head, "x2 was never all caps"
    assert "journal = {PLOS ONE}" in tail
    assert len(restored) == 1


# ── bib-audit keys ──────────────────────────────────────────────────────────
# Keys accepted in the hand-run audit this scheme was taken from.


@pytest.mark.parametrize(
    "author, title, year, key",
    [
        (
            "von Neumann, John",
            "Zur Operatorenmethode in der klassischen Mechanik",
            "1932",
            "VonNeumann1932Operatorenmethode",
        ),
        ("Han Xiao and Kashif Rasul", "{Fashion-MNIST}: a Novel Image Dataset", "2017", "Xiao2017FashionMNIST"),
        ("Hadi M. Dolatabadi", r"$\ell_\infty$-Robustness and Beyond", "2022", "Dolatabadi2022Robustness"),
        (r"Buzs\'{a}ki, Gy\"{o}rgy", "Neural syntax: cell assemblies", "2010", "Buzsaki2010Neural"),
        ("De Handschutter, Pierre", "A survey on deep matrix factorizations", "2021", "DeHandschutter2021Survey"),
        (
            "{TorchVision maintainers and contributors}",
            "TorchVision: PyTorch's Computer Vision library",
            "2016",
            "TorchVision2016TorchVision",
        ),
        ("", "{P-AGI}: The 1st Post-{AGI} Science and Society Workshop", "2026", "PAGI2026PostAGI"),
    ],
)
def test_base_key(author, title, year, key):
    fields = {"title": title, "year": year} | ({"author": author} if author else {})
    assert bibaudit.base_key({"type": "article", "key": "x", "fields": fields}) == key


def test_key_collision_takes_the_venue_then_a_letter():
    import re as _re

    venues = [
        {
            "acronym": "ICML",
            "type": "inproceedings",
            "canonical": "",
            "re": _re.compile("machine learning"),
            "adapter": "",
        }
    ]

    def e(key, journal):
        fields = {"author": "Doe, Jane", "title": "Robust things", "year": "2020", "journal": journal}
        return {"type": "article", "key": key, "fields": fields}

    keys = bibaudit.assign_keys(
        [e("a", "International Conference on Machine Learning"), e("b", "Nature"), e("c", "Nature")], venues
    )
    assert keys == ["Doe2020RobustICML", "Doe2020RobustNA", "Doe2020RobustNB"]


# ── bib-audit.version_year ──────────────────────────────────────────────────
# An unpinned preprint cites the year of v1 — unless title or authors changed
# across versions, then the year of the first version carrying the final ones.


def _arx(version, updated, title, authors):
    return {
        "arxiv": "2301.00001",
        "year": 2023,
        "title": title,
        "authors": bibaudit.split_authors(authors),
        "extra": {"version": version, "updated": updated},
    }


def test_version_year_stays_on_v1_when_nothing_changed():
    latest = _arx(3, "2025-02-01", "A title", "Doe, Jane")
    older = {
        "2301.00001v1": _arx(1, "2023-01-02", "A title", "Doe, Jane"),
        "2301.00001v2": _arx(2, "2024-05-01", "A title", "Doe, Jane"),
    }
    assert bibaudit.version_year(latest, older) == 2023


def test_version_year_moves_to_the_version_that_fixed_the_authors():
    latest = _arx(3, "2025-02-01", "A title", "Doe, Jane and Roe, Rich")
    older = {
        "2301.00001v1": _arx(1, "2023-01-02", "A title", "Doe, Jane"),
        "2301.00001v2": _arx(2, "2024-05-01", "A title", "Doe, Jane and Roe, Rich"),
    }
    assert bibaudit.version_year(latest, older) == 2024


# ── bib-audit.content_hash ──────────────────────────────────────────────────
# The cache key: blind to key, field order, bracing, escaping and month
# spelling (all of which bibtex-tidy changes), sensitive to any real edit.


def test_content_hash_ignores_layout_and_catches_edits():
    a = bibaudit.parse_bib("@article{k1, title={Caf{\\'e} {Theory}}, year={2020}, month=jan}")["entries"][0]
    b = bibaudit.parse_bib("@article{K2,\n  month = {1},\n  year = 2020,\n  title = {Café Theory},\n}")["entries"][0]
    c = bibaudit.parse_bib("@article{k1, title={Cafe Theory}, year={2020}, month=jan}")["entries"][0]
    assert bibaudit.content_hash(a) == bibaudit.content_hash(b)
    assert bibaudit.content_hash(a) != bibaudit.content_hash(c)


# ── bib-audit.parse_bib ─────────────────────────────────────────────────────


def test_parse_bib_quarantines_a_broken_entry_without_losing_the_next():
    parsed = bibaudit.parse_bib("@misc{broken, title = {unbalanced }\n@article{ok, title={Fine}, month=jan}\n")
    assert [e["key"] for e in parsed["entries"]] == ["ok"]
    assert parsed["entries"][0]["bare"] == ["month"]
    assert len(parsed["garbage"]) == 1


# ── bib-audit.apply_record ──────────────────────────────────────────────────
# A correction never degrades what the entry already had right: Crossref records
# only the first page of some articles, and flattens LaTeX math in titles.


def _record(**kw):
    base = {
        "source": "crossref",
        "id": "10.2307/2974908",
        "type": "article",
        "title": None,
        "authors": [],
        "year": None,
        "venue": None,
        "volume": None,
        "number": None,
        "pages": None,
        "publisher": None,
        "series": None,
        "doi": None,
        "arxiv": None,
        "url": None,
        "extra": {},
    }
    return base | kw


def test_apply_record_keeps_a_page_range_the_source_truncates():
    entry = {"type": "article", "key": "k", "fields": {"title": "Isometries", "pages": "452--453", "year": "1994"}}
    res = {
        "status": "verified",
        "record": _record(title="Isometries", pages="452", year=1994, venue="The American Mathematical Monthly"),
        "ids": {},
    }
    fixed, _ = bibaudit.apply_record(entry, res, [])
    assert fixed["fields"]["pages"] == "452--453"


def test_apply_record_keeps_a_title_whose_math_the_source_flattened():
    entry = {"type": "article", "key": "k", "fields": {"title": r"Isometries of $\ell_p$-norm", "year": "1994"}}
    res = {
        "status": "verified",
        "record": _record(title="Isometries of l p -norm", year=1994, venue="The American Mathematical Monthly"),
        "ids": {},
    }
    fixed, _ = bibaudit.apply_record(entry, res, [])
    assert fixed["fields"]["title"] == r"Isometries of $\ell_p$-norm"


# ── bib-audit: reprints, editions and reviews are not the entry's publication ──
# Found on a 437-entry bibliography: a 1950 journal article matched to its 1988
# reprint in an edited volume, a 1991 book to its 2018 reissue, and a book to a
# journal review of it (whose Crossref record lists the book's author too).


def _cview(title, authors, year, type_, venue="", publisher=""):
    return _view(title, authors, year) | {"type": type_, "venue": venue, "publisher": publisher}


def _crec(title, authors, year, type_, venue=None, publisher=None):
    return _record(
        title=title, authors=bibaudit.split_authors(authors), year=year, type=type_, venue=venue, publisher=publisher
    )


def test_compatible_rejects_a_reprint_in_an_edited_volume():
    entry = _cview("Computing Machinery and Intelligence", "Turing, A. M.", 1950, "article", venue="Mind")
    reprint = _crec(
        "Computing Machinery and Intelligence",
        "Turing, A. M.",
        1988,
        "incollection",
        venue="Readings in Cognitive Science",
    )
    assert not bibaudit.compatible(entry, reprint)


@pytest.mark.parametrize(
    "title, author, year, publisher, reissued, reissuer",
    [
        (
            "Introduction to the Theory of Neural Computation",
            "Hertz, John",
            1991,
            "Perseus Publishing",
            2018,
            "CRC Press",
        ),
        ("Geometric Measure Theory", "Federer, Herbert", 1969, "Springer", 1996, "Springer Berlin Heidelberg"),
    ],
    ids=["other publisher", "same publisher"],
)
def test_compatible_rejects_another_edition_of_a_book(title, author, year, publisher, reissued, reissuer):
    """A book more than a year away is another edition, whoever published it."""
    entry = _cview(title, author, year, "book", publisher=publisher)
    assert not bibaudit.compatible(entry, _crec(title, author, reissued, "book", publisher=reissuer))


def test_compatible_accepts_a_wrong_year_in_the_same_journal():
    entry = _cview(
        "Gradient-based learning applied to document recognition",
        "LeCun, Yann",
        2002,
        "article",
        venue="Proceedings of the IEEE",
    )
    record = _crec(
        "Gradient-based learning applied to document recognition",
        "LeCun, Y.",
        1998,
        "article",
        venue="Proceedings of the IEEE",
    )
    assert bibaudit.compatible(entry, record)


def test_a_review_of_a_book_is_not_the_book():
    entry = _cview("What Is the Name of This Book?", "Smullyan, Raymond M.", 1978, "book", publisher="Prentice-Hall")
    review = _crec(
        "What is the Name of this Book?: The Riddle of Dracula and Other Logical Puzzles",
        "Boolos, George and Smullyan, Raymond M.",
        1979,
        "article",
        venue="The Philosophical Review",
    )
    assert not bibaudit.compatible(entry, review)
    assert bibaudit.same_work(entry, review) == "no", "a soft title needs the first authors to agree"


# ── bib-audit.merge_authors ─────────────────────────────────────────────────


def test_merge_authors_keeps_a_particle_once():
    merged = bibaudit.merge_authors(
        bibaudit.split_authors("J. v. Neumann"), [{"first": "J.", "von": "", "last": "v. Neumann", "jr": ""}]
    )
    assert bibaudit.detex(bibaudit.join_name(merged[0])) == "v. Neumann, J."


def test_merge_authors_takes_the_sources_split_of_a_compound_surname():
    merged = bibaudit.merge_authors(
        bibaudit.split_authors("Javier Del Ser"), [{"first": "Javier", "von": "", "last": "Del Ser", "jr": ""}]
    )
    assert bibaudit.join_name(merged[0]) == "Del Ser, Javier"


def test_merge_authors_keeps_the_entrys_full_given_name_over_initials():
    merged = bibaudit.merge_authors(
        bibaudit.split_authors("Bonanno, Giovanni"), [{"first": "G.", "von": "", "last": "Bonanno", "jr": ""}]
    )
    assert bibaudit.join_name(merged[0]) == "Bonanno, Giovanni"


# ── bib-audit._crossref_record ──────────────────────────────────────────────


def test_crossref_record_drops_the_journals_article_number_from_the_title():
    rec = bibaudit._crossref_record({
        "DOI": "10.1080/14786440109462720",
        "type": "journal-article",
        "title": ["LIII. On lines and planes of closest fit to systems of points in space"],
    })
    assert rec["title"] == "On lines and planes of closest fit to systems of points in space"


def test_crossref_record_reads_an_lncs_chapter_as_a_conference_paper():
    rec = bibaudit._crossref_record({
        "DOI": "10.1007/978-3-030-58592-1_29",
        "type": "book-chapter",
        "title": ["Square Attack"],
        "container-title": ["Lecture Notes in Computer Science", "Computer Vision – ECCV 2020"],
        "event": {"name": "European Conference on Computer Vision"},
    })
    assert rec["type"] == "inproceedings"
    assert rec["venue"] == "European Conference on Computer Vision"


def test_crossref_record_uses_the_article_number_when_there_are_no_pages():
    rec = bibaudit._crossref_record({
        "DOI": "10.1063/1.3223548",
        "type": "journal-article",
        "title": ["T"],
        "article-number": "105106",
    })
    assert rec["pages"] == "105106"


# ── bib-audit.apply_record: article numbers and conference years ────────────


def test_apply_record_keeps_an_article_number_over_an_internal_page_range():
    entry = {"type": "article", "key": "k", "fields": {"title": "T", "pages": "041403", "year": "2022"}}
    res = {
        "status": "verified",
        "record": _record(title="T", pages="1-10", year=2022, venue="Neurophotonics"),
        "ids": {},
    }
    fixed, _ = bibaudit.apply_record(entry, res, [])
    assert fixed["fields"]["pages"] == "041403"


def test_apply_record_keeps_the_conference_year_over_the_volumes():
    entry = {
        "type": "inproceedings",
        "key": "k",
        "fields": {"title": "Is backpropagation biologically plausible?", "year": "1989", "booktitle": "IJCNN"},
    }
    rec = _record(
        title="Is backpropagation biologically plausible?",
        year=1990,
        type="inproceedings",
        venue="International Joint Conference on Neural Networks",
        extra={"year_from_event": False, "containers": []},
    )
    fixed, _ = bibaudit.apply_record(entry, {"status": "verified", "record": rec, "ids": {}}, [])
    assert fixed["fields"]["year"] == "1989"


# ── bib-audit.clean_venue_name ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw, name",
    [
        (
            "2023 Systems and Information Engineering Design Symposium (SIEDS)",
            "Proceedings of the Systems and Information Engineering Design Symposium",
        ),
        (
            "IEEE Conference on Secure and Trustworthy Machine Learning",
            "Proceedings of the IEEE Conference on Secure and Trustworthy Machine Learning",
        ),
        (
            "Proceedings of the Tenth Italian Conference on Computational Linguistics (CLiC-it 2024)",
            "Proceedings of the Italian Conference on Computational Linguistics",
        ),
    ],
)
def test_clean_venue_name(raw, name):
    assert bibaudit.clean_venue_name(raw) == name


# ── bib-audit.normalise_entry ───────────────────────────────────────────────


def test_normalise_converts_a_workshop_entry_whatever_its_month():
    for month in ("", ", month={April}"):
        entry = bibaudit.parse_bib("@workshop{w, title={T}, author={A, B}" + month + "}")["entries"][0]
        fixed, _ = bibaudit.normalise_entry(entry)
        assert fixed["type"] == "inproceedings"


def test_normalise_makes_months_bare_macros():
    entry = bibaudit.parse_bib("@article{a, title={T}, journal={J}, month={April}}")["entries"][0]
    fixed, _ = bibaudit.normalise_entry(entry)
    assert fixed["fields"]["month"] == "apr" and "month" in fixed["bare"]


# ── bib-audit proceedings indices ───────────────────────────────────────────
# Index pages change format over the years; a missed index silently turns a
# published paper into an unconfirmed one.


class _PageNet:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, **_):
        return self.pages.get(url)

    def once(self, _key, compute):
        return compute()


def test_jmlr_index_reads_old_and_new_layouts():
    old = "<dl><dt>Non-negative Matrix Factorization with Sparseness Constraints <dd><b><i>Patrik O. Hoyer</i></b>; 5(Nov):1457--1469, 2004. [<a href='/papers/v5/hoyer04a.html'>abs</a>]</dl>"
    new = "<dl><dt>Scalable Approximate MCMC Algorithms for the Horseshoe Prior</dt><dd><b><i>James Johndrow, Paulo Orenstein</i></b>; (73):1&minus;61, 2020. [<a href='/papers/v21/19-536.html'>abs</a>]</dl>"
    net = _PageNet({"https://jmlr.org/papers/v5/": old, "https://jmlr.org/papers/v21/": new})
    (a,), (b,) = bibaudit._jmlr_volume(net, 5), bibaudit._jmlr_volume(net, 21)
    assert (a["pages"], a["number"], a["year"]) == ("1457--1469", None, 2004)
    assert (b["pages"], b["number"], b["year"]) == ("1--61", "73", 2020)


def test_pmlr_index_reads_every_label_form_and_skips_workshops():
    items = [
        (125, "COLT 2020 Proceedings"),
        (99, "COLT 2019"),
        (75, "Proceedings of COLT 2018"),
        (202, "Proceedings of ICML 2023"),
        (251, "Proceedings of GRaM at ICML 2024"),
    ]
    html = "".join(f'<li><a href="v{v}"><b>Volume {v}</b></a> {label}</li>' for v, label in items)
    vols = bibaudit._pmlr_volumes(_PageNet({"https://proceedings.mlr.press/": html}))
    assert vols == {("COLT", 2020): 125, ("COLT", 2019): 99, ("COLT", 2018): 75, ("ICML", 2023): 202}


def test_mangled_author_lists_are_noticed():
    view = _view("T", "{Garnier} and {Simon} and {Ross} and {Noam} and {Rudis} and {Robert}", 2024)
    assert bibaudit._mangled_authors(view)
    assert not bibaudit._mangled_authors(_view("T", "{OpenAI} and Doe, Jane and Roe, Rich and Poe, Pat", 2024))


# ── bib-audit: conference-site indices and OpenReview's budget ─────────────


class _CountingNet(_PageNet):
    def __init__(self, pages):
        super().__init__(pages)
        self.urls = []

    def get(self, url, **kw):
        self.urls.append(url)
        return super().get(url, **kw)

    def get_json(self, url, ttl=None):
        import json

        body = self.get(url)
        return json.loads(body) if body else None


def test_virtual_index_reads_accepted_papers_once_each():
    import json

    rows = [
        {
            "name": "A Paper",
            "decision": "Accept: poster",
            "paper_url": "https://openreview.net/forum?id=x",
            "authors": [{"fullname": "Jane Doe"}],
        },
        {
            "name": "A Paper",
            "decision": "Accept: poster",
            "paper_url": "https://openreview.net/forum?id=x",
            "authors": [{"fullname": "Jane Doe"}],
        },
        {"name": "Rejected", "decision": "Reject", "paper_url": "https://openreview.net/forum?id=y", "authors": []},
    ]
    net = _CountingNet({
        "https://iclr.cc/static/virtual/data/iclr-2023-orals-posters.json": json.dumps({"results": rows})
    })
    (rec,) = bibaudit._virtual_index(net, "iclr", 2023)
    assert (rec["title"], rec["year"], bibaudit.surname(rec["authors"][0])) == ("A Paper", 2023, "doe")


def test_openreview_older_api_is_asked_only_for_old_work():
    """api.openreview.net allows 5 requests a minute; asking it for every entry
    stalled a 437-entry run for tens of minutes."""
    import json

    empty = json.dumps({"notes": []})
    pages = {}
    for api in ("api2.openreview.net", "api.openreview.net"):
        for t in ("New Work", "Old Work"):
            pages[
                f"https://{api}/notes/search?term={t.replace(' ', '%20')}&type=terms&content=title&source=forum&limit=10"
            ] = empty
    net = _CountingNet(pages)
    bibaudit._openreview_search(net, "New Work", 2024)
    assert not any("//api.openreview.net" in u for u in net.urls)
    bibaudit._openreview_search(net, "Old Work", 2018)
    assert any("//api.openreview.net" in u for u in net.urls)


def test_complete_leaves_a_conference_site_record_alone():
    """A NeurIPS record from the conference site has no papers.nips.cc hash; the
    completion step once raised KeyError on it and aborted a whole run."""
    import json

    body = json.dumps({
        "results": [{"name": "A Paper", "decision": "Accept (poster)", "paper_url": "u", "authors": []}]
    })
    net = _CountingNet({"https://neurips.cc/static/virtual/data/neurips-2025-orals-posters.json": body})
    (rec,) = bibaudit._virtual_index(net, "neurips", 2025)
    assert bibaudit._complete(net, rec) == rec


# ── bib-audit: the fourth round on the 437-entry bibliography ───────────────


def test_a_conference_site_record_never_reorders_authors():
    """ICLR's own paper list does not keep the paper's author order (Wong, Rice,
    Kolter came back as Rice, Wong, Kolter)."""
    entry = {
        "type": "inproceedings",
        "key": "k",
        "fields": {
            "title": "Fast is better than free",
            "author": "Eric Wong and Leslie Rice and J. Zico Kolter",
            "year": "2020",
        },
    }
    rec = _record(
        source="iclr-site",
        title="Fast is better than free",
        year=2020,
        type="inproceedings",
        venue="International Conference on Learning Representations",
        authors=bibaudit.split_authors("Leslie Rice and Eric Wong and Zico Kolter"),
    )
    fixed, _ = bibaudit.apply_record(entry, {"status": "verified", "record": rec, "ids": {}}, [])
    assert fixed["fields"]["author"] == entry["fields"]["author"]


@pytest.mark.parametrize("comment", ["10 pages, 11 figures, submitted for ICLR 2016", "Under review at NeurIPS 2023"])
def test_a_submission_is_not_a_venue_hint(comment):
    rows = [
        {"acronym": "ICLR", "type": "inproceedings", "canonical": "", "re": re.compile(r"\biclr\b"), "adapter": "iclr"},
        {
            "acronym": "NeurIPS",
            "type": "inproceedings",
            "canonical": "",
            "re": re.compile(r"\bneurips\b"),
            "adapter": "neurips",
        },
    ]
    assert bibaudit._hint_venues(comment, rows) == []


def test_an_affirmative_comment_is_a_venue_hint():
    rows = [
        {
            "acronym": "COLT",
            "type": "inproceedings",
            "canonical": "",
            "re": re.compile(r"\bcolt\b"),
            "adapter": "pmlr:COLT",
        }
    ]
    ((row, year),) = bibaudit._hint_venues("Appears in COLT 2019 with the title ...", rows)
    assert (row["acronym"], year) == ("COLT", 2019)


def test_a_linked_arxiv_record_renamed_across_versions_is_the_same_work():
    authors = "Guang Lin and Zerui Tao and Jianhai Zhang"
    entry, arxiv = (
        _view("Robust Diffusion Models for Adversarial Purification", authors, 2024),
        _view("Adversarial Guided Diffusion Models for Adversarial Purification", authors, 2024),
    )
    assert bibaudit.same_work(entry, arxiv, linked=True) == "soft"
    assert bibaudit.same_work(entry, arxiv) == "no", "without the identifier a different title stays a different work"


def test_apply_record_keeps_an_entry_year_that_is_one_of_the_works_dates():
    """Online-first 2022, print 2024: an entry saying 2022 is not wrong."""
    entry = {
        "type": "article",
        "key": "k",
        "fields": {"title": "Recent advances", "year": "2022", "journal": "Information Geometry"},
    }
    rec = _record(title="Recent advances", year=2024, venue="Information Geometry", extra={"years": [2022, 2024]})
    fixed, _ = bibaudit.apply_record(entry, {"status": "verified", "record": rec, "ids": {}}, [])
    assert fixed["fields"]["year"] == "2022"


def test_openreview_older_api_is_still_asked_when_the_newer_has_only_a_preprint():
    """Auto-Encoding Variational Bayes: api2 holds the CoRR record with the exact
    title, only the older API the ICLR 2014 one."""
    import json

    corr = {
        "forum": "c",
        "content": {
            "title": {"value": "Old Work"},
            "venueid": {"value": "dblp.org/journals/CORR/2013"},
            "venue": {"value": "CoRR 2013"},
        },
    }
    q = "Old%20Work&type=terms&content=title&source=forum&limit=10"
    net = _CountingNet({
        f"https://api2.openreview.net/notes/search?term={q}": json.dumps({"notes": [corr]}),
        f"https://api.openreview.net/notes/search?term={q}": json.dumps({"notes": []}),
    })
    bibaudit._openreview_search(net, "Old Work", 2013)
    assert any("//api.openreview.net" in u for u in net.urls)


def test_a_lookup_that_met_a_skipped_host_is_flagged_for_its_own_thread_only():
    import threading

    net = bibaudit.Net(offline=False)
    net.down.add("export.arxiv.org")
    seen = {}

    def work(name, url):
        net.begin()
        net.get(url)
        seen[name] = net.missed()

    t = threading.Thread(target=work, args=("arxiv", "https://export.arxiv.org/api/query?id_list=x"))
    t.start()
    t.join()
    net.begin()
    seen["main"] = net.missed()
    assert seen == {"arxiv": True, "main": False}


def test_crossref_search_puts_the_author_in_the_citation_string():
    """A separate `query.author` returned nothing for "Boguna" (Crossref: "Boguñá")
    and for a Dheeraj whom Crossref files under "M N"."""
    import json

    net = _CountingNet({})
    net.get = lambda url, **kw: (net.urls.append(url), json.dumps({"message": {"items": []}}))[1]
    bibaudit._crossref_search(net, "Models of social networks", "Boguna", context="Physical Review E 2004")
    (url,) = net.urls
    assert "query.author" not in url and "Boguna" in url and "Physical+Review+E+2004" in url


def test_datacite_title_search_ands_the_title_words():
    import json

    net = _CountingNet({})
    net.get = lambda url, **kw: (net.urls.append(url), json.dumps({"data": []}))[1]
    bibaudit.arxiv_search(net, "Intriguing properties of neural networks")
    assert "titles.title%3A%28Intriguing+AND+properties+AND+neural+AND+networks%29" in net.urls[0]


def test_normalise_moves_a_web_pages_note_url_to_url():
    entry = bibaudit.parse_bib(r"@misc{m, title={Site}, author={Doe, J.}, note={\url{https://a.b/c}}}")["entries"][0]
    fixed, _ = bibaudit.normalise_entry(entry)
    assert fixed["fields"].get("url") == "https://a.b/c" and "note" not in fixed["fields"]


def test_apply_record_never_re_dates_a_book():
    entry = {
        "type": "book",
        "key": "k",
        "fields": {"title": "Bayesian Reasoning and Machine Learning", "year": "2011", "publisher": "CUP"},
    }
    rec = _record(
        title="Bayesian Reasoning and Machine Learning",
        year=2012,
        type="book",
        publisher="Cambridge University Press",
        extra={"years": [2012]},
    )
    fixed, _ = bibaudit.apply_record(entry, {"status": "verified", "record": rec, "ids": {}}, [])
    assert fixed["fields"]["year"] == "2011"


def test_slot_holder_checks_pmlr_volumes_of_the_claimed_venue_year_only():
    import re as _re

    index = '<li><a href="v202"><b>Volume 202</b></a> Proceedings of ICML 2023</li><li><a href="v40"><b>Volume 40</b></a> COLT 2015 Proceedings</li>'
    volume = (
        "@inproceedings{p1, title={A Real Paper}, author={Roe, Rich}, booktitle={ICML}, year={2023}, pages={100--110}}"
    )
    net = _PageNet({
        "https://proceedings.mlr.press/": index,
        "https://proceedings.mlr.press/v202/assets/bib/bibliography.bib": volume,
        "https://proceedings.mlr.press/v40/assets/bib/bibliography.bib": volume,
    })
    venues = [
        {
            "acronym": "ICML",
            "type": "inproceedings",
            "canonical": "ICML",
            "re": _re.compile("machine learning"),
            "adapter": "pmlr:ICML",
        }
    ]

    def claim(vol):
        fields = {
            "title": "A Fabricated Title",
            "author": "Doe, Jane",
            "year": "2023",
            "booktitle": "International Conference on Machine Learning",
            "volume": vol,
            "pages": "100--110",
        }
        entry = {"type": "inproceedings", "key": "k", "fields": fields}
        return bibaudit._slot_holder(net, bibaudit.entry_view(entry), entry, venues)

    assert claim("202")["title"] == "A Real Paper"
    assert claim("40") is None, "volume 40 is COLT 2015's, not ICML 2023's"


# ── bib-audit.fullest_names ─────────────────────────────────────────────────
# The rule: a name is completed only from what a record of the same work (or
# its author registry) spells, with every aligned initial agreeing; nothing is
# inferred and nobody is reordered.


def _registry(names):
    return [[{**a, "_source": "openalex"} for a in bibaudit.split_authors(names)]]


@pytest.mark.parametrize(
    "entry, registry, expected",
    [
        ("J. v. Neumann", "John von Neumann", "von Neumann, John"),
        ("J. V. Neumann", "John von Neumann", "von Neumann, John"),
        (
            "Bonanno, G. and Caldarelli, G.",
            "Giovanni Bonanno and Guido Caldarelli",
            "Bonanno, Giovanni and Caldarelli, Guido",
        ),
        ("Buzsaki, G.", "György Buzsáki", "Buzsáki, György"),
        ("Lecun, Y.", "Yann LeCun", "LeCun, Yann"),
        ("Dupont, J.-P.", "Jean-Pierre Dupont", "Dupont, Jean-Pierre"),
        ("van der Waals, J. D.", "Johannes Diderik van der Waals", "van der Waals, Johannes Diderik"),
    ],
)
def test_fullest_names_completes_from_attested_spellings(entry, registry, expected):
    names, notes = bibaudit.fullest_names(bibaudit.split_authors(entry), _registry(registry))
    assert bibaudit.authors_field(names) == expected and notes


@pytest.mark.parametrize(
    "entry, registry",
    [
        ("Smith, J.", "Robert Smith"),  # initials disagree: another person
        ("Hopfield, John J", "J. J. Hopfield"),  # the entry is already the fuller
        ("Turing, A. M.", "A. M. TURING"),  # capitals are not information
        ("Wong, Eric and Rice, Leslie", "Leslie Rice and Eric Wong"),  # order is never touched
    ],
)
def test_fullest_names_leaves_what_no_record_improves(entry, registry):
    before = bibaudit.split_authors(entry)
    names, notes = bibaudit.fullest_names(before, _registry(registry))
    assert bibaudit.authors_field(names) == bibaudit.authors_field(before) and not notes


# ── bib-audit: optional credentials, degrading when refused ────────────────


def test_credentials_come_from_the_environment_and_are_optional(monkeypatch):
    for name in ("S2_API_KEY", "OPENALEX_API_KEY", "OPENREVIEW_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert bibaudit.credentials() == {}
    monkeypatch.setenv("S2_API_KEY", "k1")
    monkeypatch.setenv("OPENALEX_API_KEY", "k2")
    monkeypatch.setenv("OPENREVIEW_TOKEN", "t3")
    auth = bibaudit.credentials()
    assert auth["api.semanticscholar.org"] == {"x-api-key": "k1"}
    assert auth["api.openalex.org"] == {"Authorization": "Bearer k2"}
    assert auth["api.openreview.net"] == auth["api2.openreview.net"] == {"Authorization": "Bearer t3"}


def test_a_refused_credential_is_dropped_and_the_request_repeated_anonymously(monkeypatch):
    import email.message
    import io
    import urllib.error

    sent = []

    class _Resp(io.BytesIO):
        headers = email.message.Message()

    def fake_urlopen(req, timeout=None):
        sent.append(dict(req.header_items()))
        if req.get_header("X-api-key"):
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", email.message.Message(), None)
        return _Resp(b'{"ok": true}')

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", fake_urlopen)
    net = bibaudit.Net(auth={"api.semanticscholar.org": {"x-api-key": "bad"}})
    net.last["api.semanticscholar.org"] = -1e9
    assert net.get_json("https://api.semanticscholar.org/graph/v1/paper/x") == {"ok": True}
    assert "X-api-key" in sent[0] and "X-api-key" not in sent[1]
    assert "api.semanticscholar.org" not in net.auth and "credentials rejected" in net.notes[0]


# ── bib-audit: Semantic Scholar, DBLP and OpenAlex records ─────────────────


def test_s2_record_reads_a_conference_paper_and_an_arxiv_only_one():
    conf = bibaudit._s2_record({
        "paperId": "p",
        "title": "Deep Residual Learning for Image Recognition",
        "year": 2016,
        "publicationVenue": {"name": "Computer Vision and Pattern Recognition", "type": "conference"},
        "journal": {
            "name": "2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR)",
            "pages": "770-778",
        },
        "externalIds": {"DOI": "10.1109/CVPR.2016.90", "DBLP": "conf/cvpr/HeZRS16"},
        "authors": [{"name": "Kaiming He"}],
        "publicationTypes": ["Conference"],
    })
    assert (conf["type"], conf["pages"], conf["doi"], conf["extra"]["dblp"]) == (
        "inproceedings",
        "770--778",
        "10.1109/cvpr.2016.90",
        "conf/cvpr/HeZRS16",
    )
    pre = bibaudit._s2_record({
        "paperId": "q",
        "title": "T",
        "venue": "arXiv.org",
        "journal": {"name": "ArXiv", "volume": "abs/2301.00001"},
        "authors": [],
    })
    assert (pre["type"], pre["venue"], pre["volume"]) == ("preprint", None, None)


def test_dblp_record_reads_order_suffixes_and_arxiv_published_proceedings():
    b = {
        "pub": {"value": "https://dblp.org/rec/journals/corr/KingmaW13"},
        "t": {"value": "Auto-Encoding Variational Bayes."},
        "venue": {"value": "ICLR"},
        "year": {"value": "2014"},
        "au": {"value": "2=Max Welling|1=Diederik P. Kingma 0001"},
    }
    rec = bibaudit._dblp_record(b)
    assert (rec["type"], rec["venue"], rec["year"], rec["title"]) == (
        "inproceedings",
        "ICLR",
        2014,
        "Auto-Encoding Variational Bayes",
    )
    assert [bibaudit.join_name(a) for a in rec["authors"]] == ["Kingma, Diederik P.", "Welling, Max"]
    corr = bibaudit._dblp_record({
        **b,
        "pub": {"value": "https://dblp.org/rec/journals/corr/abs-1"},
        "venue": {"value": "CoRR"},
    })
    assert (corr["type"], corr["venue"]) == ("preprint", None)


def test_openalex_records_carry_byline_and_registry_names_in_one_unicode_form():
    w = {
        "doi": "https://doi.org/10.1103/PhysRevE.70.056122",
        "display_name": "Models of social networks",
        "publication_year": 2004,
        "biblio": {"volume": "70", "first_page": "056122", "last_page": "056122"},
        "authorships": [{"raw_author_name": "A. Díaz-Guilera", "author": {"display_name": "Albert Dı́az‐Guilera"}}],
    }
    byline, registry = bibaudit._openalex_records(w)
    assert byline["doi"] == "10.1103/physreve.70.056122"
    assert bibaudit.join_name(byline["authors"][0]) == "Díaz-Guilera, A."
    assert bibaudit.join_name(registry["authors"][0]) == "Díaz-Guilera, Albert"


@pytest.mark.parametrize(
    "a, b, agree",
    [
        ("PLoS ONE", "PLOS ONE", True),
        ("Phys. Rev. E", "Physical Review E", True),
        ("Physical Review E: Statistical, Nonlinear, and Soft Matter Physics", "Physical Review E", True),
        ("Journal of Machine Learning Research", "J. Mach. Learn. Res.", True),
        ("Nature", "Nature Physics", False),
        ("Physical Review A", "Physical Review E", False),
        ("Proc. Natl. Acad. Sci.", "Proceedings of the National Academy of Sciences", True),
        ("PNAS", "Proceedings of the National Academy of Sciences", True),
        ("The Bulletin of Mathematical Biophysics", "Bulletin of Mathematical Biology", False),
        ("The European Physical Journal B - Condensed Matter", "The European Physical Journal B", False),
        ("Chemical Physics", "Chemistry Physics", False),
    ],
)
def test_venues_agree(a, b, agree):
    assert bibaudit._venues_agree(a, b) is agree


def test_a_keyless_best_effort_source_being_down_leaves_entries_checked():
    """Semantic Scholar without a key answers 429 and drops out of every run; that
    must not turn every entry that asked it into `unchecked` (it hid two
    fabricated-slot findings). With a key, its absence does count."""
    for auth, counted in (({}, False), ({"api.semanticscholar.org": {"x-api-key": "k"}}, True)):
        net = bibaudit.Net(auth=auth)
        net.down.add("api.semanticscholar.org")
        net.begin()
        net.get("https://api.semanticscholar.org/graph/v1/paper/search/match?query=x")
        assert net.missed() is counted


def test_apply_record_does_not_keep_a_venue_of_another_kind():
    """A DBLP proceedings record for an entry filed as a journal article: the
    entry's journal name must not become the booktitle."""
    entry = {
        "type": "article",
        "key": "k",
        "fields": {
            "title": "Adversarial Examples",
            "journal": "Artificial Intelligence Safety and Security",
            "year": "2017",
        },
    }
    rec = _record(source="dblp", title="Adversarial Examples", type="inproceedings", venue="Some Conference", year=2017)
    fixed, _ = bibaudit.apply_record(entry, {"status": "verified", "record": rec, "ids": {}}, [])
    assert fixed["fields"].get("booktitle") != "Artificial Intelligence Safety and Security"


def test_apply_record_leaves_a_preprints_own_arxiv_fields_unlogged():
    entry = {
        "type": "misc",
        "key": "k",
        "fields": {
            "title": "Gaussian Error Linear Units (GELUs)",
            "eprint": "1606.08415",
            "archiveprefix": "arXiv",
            "primaryclass": "cs.LG",
            "year": "2016",
        },
    }
    rec = _record(
        source="arxiv",
        id="1606.08415",
        title="Gaussian Error Linear Units (GELUs)",
        type="preprint",
        arxiv="1606.08415",
        year=2016,
        extra={"category": "cs.LG"},
    )
    _, changes = bibaudit.apply_record(
        entry, {"status": "preprint", "record": rec, "ids": {}, "reference_year": 2016}, []
    )
    assert not [c for c in changes if c["field"] in ("eprint", "archiveprefix", "primaryclass")]


@pytest.mark.parametrize("etype", ["software", "misc"])
def test_a_code_host_is_not_a_venue(etype):
    src = (
        "@"
        + etype
        + r"{t, title={TorchVision}, author={{TorchVision maintainers}}, year={2016}, journal={GitHub repository}, publisher={GitHub}, howpublished={\url{https://github.com/pytorch/vision}}}"
    )
    fixed, _ = bibaudit.normalise_entry(bibaudit.parse_bib(src)["entries"][0])
    assert "journal" not in fixed["fields"] and "publisher" not in fixed["fields"]
    assert bibaudit.is_web(fixed)


def test_a_biorxiv_preprint_keeps_its_own_form():
    """Crossref's posted-content record verifies a bioRxiv entry: metadata only,
    no arXiv eprint fields (there is no arXiv id to build them from)."""
    entry = {
        "type": "article",
        "key": "k",
        "fields": {
            "title": "Brain-Score: Which network is most brain-like?",
            "journal": "bioRxiv",
            "year": "2018",
            "author": "Schrimpf, Martin",
        },
    }
    rec = _record(
        source="crossref",
        id="10.1101/407007",
        title="Brain-Score: Which network is most brain-like?",
        type="preprint",
        venue="bioRxiv",
        year=2018,
        authors=bibaudit.split_authors("Schrimpf, Martin and Kubilius, Jonas"),
        extra={"years": [2018]},
    )
    fixed, _ = bibaudit.apply_record(entry, {"status": "verified", "record": rec, "ids": {}}, [])
    assert fixed["type"] == "article" and fixed["fields"]["journal"] == "bioRxiv" and "eprint" not in fixed["fields"]
    assert bibaudit._preprint_entry(bibaudit.entry_view(entry), rec)


# ── bib-audit: review round (H1–H4, M2, M3, M7, L2, L4) ─────────────────────


def test_names_are_completed_only_from_bylines():
    """H1: the paper's byline decides; a registry or DBLP profile name never does."""
    entry = {"type": "article", "key": "k", "fields": {"title": "T", "author": "Das, Abhishek"}}
    registry = {"source": "openalex-registry", "authors": bibaudit.split_authors("Abhishek Kumar Das")}
    dblp = {"source": "dblp", "authors": bibaudit.split_authors("Abhishek Kumar Das")}
    assert bibaudit.complete_names(entry, [registry, dblp]) == (entry, [])
    byline = {"source": "crossref", "authors": bibaudit.split_authors("Das, Abhishek K.")}
    fixed, changes = bibaudit.complete_names(entry, [byline])
    assert fixed["fields"]["author"] == "Das, Abhishek K." and changes


def test_a_profile_source_does_not_rewrite_an_intact_author_list():
    entry = {
        "type": "inproceedings",
        "key": "k",
        "fields": {"title": "Adam", "author": "Kingma, Diederik and Ba, Jimmy", "year": "2015"},
    }
    rec = _record(
        source="dblp",
        title="Adam",
        type="inproceedings",
        venue="ICLR",
        year=2015,
        authors=bibaudit.split_authors("Diederik P. Kingma and Jimmy Ba"),
    )
    fixed, _ = bibaudit.apply_record(entry, {"status": "verified", "record": rec, "ids": {}}, [])
    assert fixed["fields"]["author"] == "Kingma, Diederik and Ba, Jimmy"


def test_initials_written_together_are_not_duplicated():
    """H2: "David GT" + a byline "David G. T." gave "David GT T."."""
    names, _ = bibaudit.fullest_names(
        bibaudit.split_authors("Barrett, David GT"),
        [[{**a, "_source": "crossref"} for a in bibaudit.split_authors("Barrett, David G. T.")]],
    )
    assert bibaudit.authors_field(names) == "Barrett, David G. T."


def test_disagreeing_bylines_are_listed_for_review():
    evidence = [
        {"source": "crossref", "authors": bibaudit.split_authors("Smith, Jane")},
        {"source": "arxiv", "authors": bibaudit.split_authors("Smith, Robert")},
    ]
    assert bibaudit.name_conflicts(bibaudit.split_authors("Smith, J."), evidence)


def test_a_cache_from_other_rules_is_not_trusted():
    """H3: entries settled under older rules are audited again."""
    old = {"version": 1, "rules": "older", "entries": {"h": {"status": "verified"}}}
    assert bibaudit.usable_cache(old)["entries"] == {}
    current = {"version": 1, "rules": bibaudit.RULES_VERSION, "entries": {"h": {"status": "verified"}}}
    assert bibaudit.usable_cache(current)["entries"] == {"h": {"status": "verified"}}


def test_a_conference_paper_and_its_same_year_journal_version_are_two_works():
    """H4: same title, first author and year, different venues: not merged."""
    conf = bibaudit.parse_bib(
        "@inproceedings{a, title={Deep Things}, author={Doe, Jane}, year={2020}, booktitle={Advances in Neural Information Processing Systems}}"
    )["entries"][0]
    jour = bibaudit.parse_bib(
        "@article{b, title={Deep Things}, author={Doe, Jane}, year={2020}, journal={Journal of Machine Learning Research}}"
    )["entries"][0]
    pre = bibaudit.parse_bib(
        "@misc{c, title={Deep Things}, author={Doe, Jane}, year={2020}, eprint={2001.00001}, archiveprefix={arXiv}}"
    )["entries"][0]
    groups, _ = bibaudit.dedupe([conf, jour], [None, None])
    assert len(groups) == 2
    groups, _ = bibaudit.dedupe([conf, pre], [None, None])
    assert len(groups) == 1


def test_pinned_keys_survive_and_fresh_keys_avoid_them():
    """M2: a key assigned by an earlier run stays; a new entry gets a fresh key
    that cannot collide with it."""
    e = lambda k, t: {
        "type": "article",
        "key": k,
        "fields": {"author": "Doe, Jane", "title": t, "year": "2020", "journal": "Nature"},
    }
    keys = bibaudit.pin_keys([e("x", "Robust things"), e("y", "Robust stuff")], [], ["Doe2020Robust", None])
    assert keys[0] == "Doe2020Robust" and keys[1] != "Doe2020Robust" and keys[1].startswith("Doe2020Robust")


def test_harmonise_names_uses_an_unambiguous_fuller_form_only():
    a = bibaudit.parse_bib("@article{a, title={A}, author={LeCun, Y.}, year={2015}}")["entries"][0]
    b = bibaudit.parse_bib("@article{b, title={B}, author={LeCun, Yann}, year={2016}}")["entries"][0]
    z1 = bibaudit.parse_bib("@article{c, title={C}, author={Zhang, Y.}, year={2017}}")["entries"][0]
    z2 = bibaudit.parse_bib("@article{d, title={D}, author={Zhang, Yu}, year={2018}}")["entries"][0]
    z3 = bibaudit.parse_bib("@article{e, title={E}, author={Zhang, Yi}, year={2019}}")["entries"][0]
    out, _ = bibaudit.harmonise_names([a, b, z1, z2, z3])
    assert out[0]["fields"]["author"] == "LeCun, Yann"
    assert out[2]["fields"]["author"] == "Zhang, Y.", "Yu or Yi: ambiguous, left alone"


@pytest.mark.parametrize(
    "title, protected",
    [
        (
            "GPTs are GPTs: Labor market impact potential of LLMs",
            "{GPTs} are {GPTs}: Labor market impact potential of {LLMs}",
        ),
        ("A 3D U-Net for users", "A {3D} {U-Net} for users"),
        ("Deep Residual Learning for Image Recognition", "Deep Residual Learning for Image Recognition"),
        ("{BERT}: Pre-training", "{BERT}: Pre-training"),
        (r"Isometries of $\ell_p$-norm on ImageNet", r"Isometries of $\ell_p$-norm on {ImageNet}"),
    ],
)
def test_protect_title(title, protected):
    assert bibaudit.protect_title(title) == protected


def test_journal_names_come_from_one_authority_then_the_alias_table():
    """M7: the name Crossref's latest articles carry, by ISSN (found through OpenAlex
    when the entry has none); the table only when that authority has nothing."""
    import json
    import urllib.parse

    class _Net(_CountingNet):
        missing = False

        def get(self, url, **_):
            self.urls.append(url)
            if "api.crossref.org/journals/1539-3755/works" in url:
                return json.dumps({"message": {"items": [{"container-title": ["Physical Review E"]}] * 3}})
            if "api.crossref.org/journals/0007-4985/works" in url:
                return json.dumps({"message": {"items": [{"container-title": ["Bulletin of Mathematical Biology"]}]}})
            if "api.crossref.org/journals/2047-7538/works" in url:
                return json.dumps({"message": {"items": [{"container-title": ["Light: Science &amp; Applications"]}]}})
            if "api.openalex.org/sources" in url and "Light" in urllib.parse.unquote_plus(url):
                src = {"display_name": "Light Science & Applications", "issn_l": "2047-7538", "issn": ["2047-7538"]}
                return json.dumps({"results": [src]})
            return json.dumps({"results": [], "message": {"items": []}})

        def begin(self):
            pass

        def missed(self):
            return self.missing

    net = _Net({})
    items = [
        ("Phys. Rev. E", ["1539-3755"]),
        ("Light: Science & Applications", []),
        ("Zh. Eksp. Teor. Fiz.", []),
        ("Obscure Letters", []),
        ("The Bulletin of Mathematical Biophysics", ["0007-4985"]),  # renamed since: keeps the name it appeared under
    ]
    assert bibaudit.canonical_journals_with_source(net, items, []) == [
        ("Physical Review E", "crossref:issn"),
        ("Light: Science & Applications", "crossref:name"),
        ("Zhurnal Eksperimental'noi i Teoreticheskoi Fiziki", "journals.tsv"),
        (None, None),
        (None, None),
    ]
    net.missing = True  # Crossref out of the run: nothing is decided, not even from the table
    assert bibaudit.canonical_journals_with_source(net, [("Zh. Eksp. Teor. Fiz.", ["0044-4510"])], []) == [
        (None, "unreachable")
    ]


def test_semantic_scholar_is_not_asked_without_a_key():
    class _Keyless(_CountingNet):
        def __init__(self):
            super().__init__({})
            self.auth = {}

    net = _Keyless()
    assert bibaudit.s2_batch(net, ["DOI:10.1/x"]) == {} and bibaudit.s2_match(net, "A title") == [] and not net.urls


def test_detex_reads_text_symbol_commands():
    r"""L4: bibtex-tidy writes "®" as "\textregistered{}"; both must compare equal."""
    assert (
        bibaudit.detex(r"Foundations and Trends\textregistered{} in Machine Learning")
        == "Foundations and Trends® in Machine Learning"
    )


def test_same_surname_co_authors_are_not_confused():
    """Kendall D. G. and W. S., the Mosers, the Leutgebs: a byline name belongs to
    the co-author it fits, never to another author with the same surname."""
    entry = bibaudit.split_authors("Moser, E. I. and Moser, M.-B. and Kendall, David G. and Kendall, Wilfrid S.")
    byline = [
        {
            "source": "crossref",
            "authors": bibaudit.split_authors(
                "Edvard I. Moser and May-Britt Moser and David G. Kendall and Wilfrid S. Kendall"
            ),
        }
    ]
    assert bibaudit.name_conflicts(entry, byline) == []
    names, _ = bibaudit.fullest_names(entry, [[{**a, "_source": "crossref"} for a in byline[0]["authors"]]])
    assert [bibaudit.join_name(n) for n in names[:2]] == ["Moser, Edvard I.", "Moser, May-Britt"]


def test_a_name_two_co_authors_could_complete_is_left_alone():
    names, notes = bibaudit.fullest_names(
        bibaudit.split_authors("Zhang, Y."),
        [[{**a, "_source": "crossref"} for a in bibaudit.split_authors("Yu Zhang and Yi Zhang")]],
    )
    assert bibaudit.authors_field(names) == "Zhang, Y." and not notes


def test_byline_printed_surname_first_is_read_surname_first():
    """A whole byline in "Surname I." form is reordered; one such name among "First
    Last" names is a one-letter surname (OpenAlex prints "Weinan E.") and is not."""
    flipped = bibaudit._full_names(["Cavazzoni S.", "Razzoli L.", "Paris M. G. A."])
    assert [(n["last"], n["first"]) for n in flipped] == [("Cavazzoni", "S."), ("Razzoli", "L."), ("Paris", "M. G. A.")]
    as_written = bibaudit._full_names(["Zehao Don", "Weinan E.", "Chao Ma", "J. Smith", "Smith, J.", "Wei LEE"])
    assert [(n["last"], n["first"]) for n in as_written] == [
        ("Don", "Zehao"),
        ("E.", "Weinan"),
        ("Ma", "Chao"),
        ("Smith", "J."),
        ("Smith", "J."),
        ("LEE", "Wei"),
    ]
    assert bibaudit._full_names(["Weinan E."])[0]["last"] == "E."


def test_content_hash_ignores_quote_style():
    """bibtex-tidy writes "O’Gara" as "O'Gara": the audited entry must still hit the cache."""

    def e(name):
        return {
            "type": "article",
            "key": "k",
            "fields": {"author": f"{name}, Aidan", "title": "AI deception", "year": "2024"},
        }

    assert bibaudit.content_hash(e("O’Gara")) == bibaudit.content_hash(e("O'Gara"))
    assert bibaudit.content_hash(e("O’Gara")) != bibaudit.content_hash(e("OGara"))


@pytest.mark.parametrize(
    "field, flagged",
    [
        ("Devries , Paul L. Hasburn, Javier E.", ['"Paul L. Hasburn" is not a name suffix']),
        ("Smith, John, Doe, Jane", ["3 commas in one name"]),
        ("King, Jr., Martin Luther and Gates, III, William H. and Smith, {Jr.}, John", []),
        ("Doe, Jane and Roe, Richard and others", []),
    ],
)
def test_malformed_names_flags_a_missing_and(field, flagged):
    out = bibaudit.malformed_names(field)
    assert len(out) == len(flagged) and all(f in o for f, o in zip(flagged, out, strict=True))


def test_audit_lists_a_name_bibtex_misreads(tmp_path):
    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@book{d, author = {Devries , Paul L. Hasburn, Javier E.}, title = {A First Course in Computational Physics},"
        " publisher = {Wiley}, year = 2011}\n"
    )
    s = bibaudit.audit(bib, offline=True, run_tidy=False, run_validate=False)
    assert [x["key"] for x in s["name_conflicts"]] == ["d"] and "missing" in s["name_conflicts"][0]["conflicts"][0]


def test_validation_style_is_the_one_the_tex_names(tmp_path):
    (tmp_path / "mine.bst").write_text("% a style\n")
    (tmp_path / "other.bst").write_text("% commented out in the .tex\n")
    tex = tmp_path / "main.tex"
    tex.write_text("% \\bibliographystyle{other}\n\\bibliography{refs}\n\\bibliographystyle{mine}\n")
    assert bibaudit.validation_style(None, [tex]) == (str(tmp_path / "mine.bst"), "\\bibliographystyle in the .tex")
    assert bibaudit.validation_style(str(tmp_path / "mine.bst"), [tex]) == (str(tmp_path / "mine.bst"), "given")


@pytest.mark.parametrize(
    "tex, style",
    [
        pytest.param(("main.tex", "typo.tex"), None, id="missing-tex"),
        pytest.param(
            (),
            "no-such-style-xyz",
            id="unknown-style",
            marks=pytest.mark.skipif(not __import__("shutil").which("kpsewhich"), reason="needs TeX's kpsewhich"),
        ),
    ],
)
def test_audit_with_a_bad_argument_writes_nothing(tmp_path, tex, style):
    """A mistyped .tex path or style must stop the audit before the .bib is
    rekeyed, or the citations would be left pointing at keys that no longer exist."""
    bib = tmp_path / "refs.bib"
    bib.write_text("@article{a, author = {Doe, Jane}, title = {A title}, journal = {Nature}, year = 2020}\n")
    (tmp_path / "main.tex").write_text("\\cite{a}\n")
    before = sorted(p.name for p in tmp_path.iterdir())
    with pytest.raises(FileNotFoundError, match="nothing was written"):
        bibaudit.audit(bib, tuple(tmp_path / t for t in tex), style=style, offline=True, run_tidy=False)
    assert sorted(p.name for p in tmp_path.iterdir()) == before


# ── bib-audit against a fake web ────────────────────────────────────────────


class _Web:
    """A fake internet at the `urlopen` boundary: the first route whose fragment
    occurs in the (unquoted) URL answers — a dict or list as JSON; anything else
    is a 404."""

    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def __call__(self, req, timeout=None):
        import email.message
        import io
        import json
        import urllib.error
        import urllib.parse

        class _Body(io.BytesIO):
            headers = email.message.Message()

        url = urllib.parse.unquote_plus(req.full_url)
        self.urls.append(url)
        for frag, body in self.routes:
            if frag in url:
                return _Body(json.dumps(body).encode())
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", email.message.Message(), None)


class _NoGap(UserDict):
    def get(self, key, default=None):
        return 0.0


@pytest.fixture
def web(monkeypatch, tmp_path):
    """Install a `_Web` from routes; the HTTP cache is a scratch directory, no
    credential is set and requests are not paced."""
    for var in ("S2_API_KEY", "OPENALEX_API_KEY", "OPENREVIEW_USERNAME", "OPENREVIEW_PASSWORD", "OPENREVIEW_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "http-cache"))
    monkeypatch.setattr(bibaudit, "_GAP", _NoGap())
    monkeypatch.setattr(bibaudit, "END_OF_RUN_PAUSE", 0.0, raising=False)  # the end-of-run pass, without its pause

    def install(routes):
        w = _Web(routes)
        monkeypatch.setattr(bibaudit.urllib.request, "urlopen", w)
        return w

    return install


def _cr_item(doi, kind, title, authors, year, **kw):
    """A Crossref work as the API returns it; `authors` as "Given Family" strings."""
    return {
        "DOI": doi,
        "type": kind,
        "title": [title],
        "author": [{"given": a.rsplit(" ", 1)[0], "family": a.rsplit(" ", 1)[1]} for a in authors],
        "issued": {"date-parts": [[year]]},
        **kw,
    }


@pytest.mark.parametrize(
    "entry, own, other",
    [
        (  # Crossref's record of a discussion piece on the paper, by a namesake
            (
                "@article{k, author = {David G. Kendall}, title = {A Survey of the Statistical Theory of Shape},"
                " journal = {Statistical Science}, year = 1989, volume = 4, number = 2, pages = {87--99}}"
            ),
            _cr_item(
                "10.1214/ss/1177012582",
                "journal-article",
                "A Survey of the Statistical Theory of Shape",
                ["David G. Kendall"],
                1989,
                **{"container-title": ["Statistical Science"], "volume": "4", "issue": "2", "page": "87-99"},
            ),
            _cr_item(
                "10.1214/ss/1177012586",
                "journal-article",
                "[A Survey of the Statistical Theory of Shape]: Comment",
                ["Wilfrid S. Kendall"],
                1989,
                **{"container-title": ["Statistical Science"], "volume": "4", "issue": "2", "page": "99-101"},
            ),
        ),
        (  # a journal's review of the book, the reviewer among its authors
            (
                "@book{k, author = {DeVries, Paul L. and Hasbun, Javier E.}, title = {A First Course in"
                " Computational Physics}, publisher = {Jones and Bartlett}, year = 2011}"
            ),
            _cr_item(
                "10.9999/book",
                "book",
                "A First Course in Computational Physics",
                ["Paul L. DeVries", "Javier E. Hasbun"],
                2011,
                publisher="Jones and Bartlett",
            ),
            _cr_item(
                "10.9999/review",
                "journal-article",
                "A First Course in Computational Physics",
                ["Paul L. DeVries", "Robert P. Wolf"],
                2011,
                **{"container-title": ["Computers in Physics"]},
            ),
        ),
    ],
)
def test_name_evidence_is_the_work_itself_not_a_piece_about_it(web, entry, own, other):
    web([("api.crossref.org/works?", {"message": {"items": [own, other]}})])
    e = bibaudit.parse_bib(entry)["entries"][0]
    res = bibaudit.lookup_entry(bibaudit.Net(), e, bibaudit.load_venues(), {"crossref": {}, "arxiv": {}})
    assert [r["id"] for r in res["evidence"]] == [own["DOI"]]


_PLOS = _cr_item(
    "10.1371/journal.pone.0002148",
    "journal-article",
    "Neural networks with realistic connectivity",
    ["Roberto F. Galán"],
    2008,
    **{"container-title": ["PLoS ONE"], "ISSN": ["1932-6203"], "volume": "3", "issue": "5", "page": "e2148"},
)


def test_a_second_audit_of_an_audited_bib_changes_nothing(web, tmp_path):
    """The input normaliser and the journal authority must agree ("PLOS One"), or
    the audited entry misses the cache and is looked up again on every run."""
    web([
        ("api.crossref.org/journals/1932-6203/works", {"message": {"items": [{"container-title": ["PLOS One"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": [_PLOS]}}),
    ])
    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@article{g, author = {Gal{\\'a}n, Roberto F.}, title = {Neural networks with realistic connectivity},"
        " journal = {PloS one}, year = 2008, volume = 3, number = 5, pages = {e2148},"
        " doi = {10.1371/journal.pone.0002148}}\n"
    )
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    audited = bib.read_text()
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert first["status"] == {"corrected": 1} and "PLOS One" in audited
    assert second["status"] == {"cached": 1} and bib.read_text() == audited


def test_byline_name_conflicts_are_listed_again_on_a_cached_run(web, tmp_path):
    """A cached entry is not looked up, so it has no bylines to compare: the
    conflict found by the run that settled it must still be listed."""
    oa = {
        "doi": "https://doi.org/10.1371/journal.pone.0002148",
        "display_name": "Neural networks with realistic connectivity",
        "publication_year": 2008,
        "authorships": [{"raw_author_name": "Roberto M. Galán", "author": {"display_name": "Roberto M. Galán"}}],
    }
    web([
        ("api.crossref.org/journals/1932-6203/works", {"message": {"items": [{"container-title": ["PLOS One"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": [_PLOS]}}),
        ("api.openalex.org/works?", {"results": [oa]}),
    ])
    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@article{g, author = {Gal{\\'a}n, R. F.}, title = {Neural networks with realistic connectivity},"
        " journal = {PLOS One}, year = 2008, volume = 3, number = 5, pages = {e2148},"
        " doi = {10.1371/journal.pone.0002148}}\n"
    )
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert first["name_conflicts"] and second["status"] == {"cached": 1}
    assert second["name_conflicts"] == first["name_conflicts"]


@pytest.mark.parametrize(
    "a, b, merged",
    [
        ("G.", "Giovanni", "Giovanni"),  # an initial expands
        ("JF", "John Fitzgerald", "John Fitzgerald"),
        ("Ch.", "Charles", "Charles"),  # so does an abbreviation
        ("J.-P.", "Jean-Pierre", "Jean-Pierre"),
        ("Jose", "José", "José"),  # the same name, accented
        ("Ben", "Benedict", None),  # two written names are two names, never merged
        ("Nati", "Nathan", None),
        ("Roberto", "Rodrigo", None),
        ("J.", "M.", None),
    ],
)
def test_given_names_merge_only_initials_and_accents(a, b, merged):
    assert bibaudit._merge_given(a, b) == merged and bibaudit._merge_given(b, a) == merged


# ── literature-review.verify_dois: what Crossref records about the work ─────
# Crossref puts a retraction on the retracted paper's own record under
# `updated-by`; `update-to` sits on the notice, or on the paper itself when the
# publisher marks it in place (Elsevier's "WITHDRAWN:", "REMOVED:"). Records are
# real responses, trimmed (tests/fixtures/crossref_updates.json).

_CROSSREF_WORKS = u.load_json(u.REPO_ROOT / "tests" / "fixtures" / "crossref_updates.json")["works"]


@pytest.fixture
def crossref(monkeypatch):
    """Answer `litrev_get` for api.crossref.org/works/<DOI> from the recorded
    fixtures (a DOI not there is a Crossref miss); doi.org is never asked."""
    import copy
    import types
    import urllib.parse

    by_doi = {d.lower(): m for d, m in _CROSSREF_WORKS.items()}
    overrides: dict[str, dict] = {}

    def get(url, timeout=15, strict=False):
        assert url.startswith("https://api.crossref.org/works/"), url
        doi = urllib.parse.unquote(url.removeprefix("https://api.crossref.org/works/")).lower()
        m = overrides.get(doi) or by_doi.get(doi)
        return {"message": copy.deepcopy(m)} if m else None

    monkeypatch.setattr(litrev, "litrev_get", get)
    monkeypatch.setattr(litrev, "litrev_head", lambda url, timeout=10: 404)
    monkeypatch.setattr(litrev, "time", types.SimpleNamespace(sleep=lambda s: None))  # the kernel's own binding
    return overrides


@pytest.mark.parametrize(
    "doi",
    [
        "10.1126/science.1094515",  # Hwang 2004: retracted, title unchanged
        "10.1016/S0140-6736(97)11096-0",  # Wakefield 1998: retracted, "RETRACTED:" title
        "10.1016/j.adengl.2021.11.027",  # withdrawn in place
        "10.1016/j.asr.2025.03.045",  # removed in place
        "10.29328/journal.jcmhs.1001023",  # partially retracted in place
    ],
)
def test_verify_dois_flags_a_work_that_must_not_be_cited_as_is(crossref, doi):
    r = litrev.verify_dois([doi])[doi]
    assert r["ok"] is True and r["retracted"] is True, r
    assert any(x["type"] in ("retraction", "partial_retraction", "withdrawal", "removal") for x in r["updates"])


def test_verify_dois_reads_updated_by_without_any_title_cue(crossref):
    """The Hwang record has no "RETRACTED" in its title and no `update-to`:
    `updated-by` alone must carry the verdict, with the notice it points at."""
    doi = "10.1126/science.1094515"
    r = litrev.verify_dois([doi])[doi]
    assert r["retracted"] is True
    assert {"type": "retraction", "doi": "10.1126/science.1124926"}.items() <= next(
        x for x in r["updates"] if x["type"] == "retraction"
    ).items()


def test_verify_dois_reads_an_update_the_publisher_put_on_the_work_itself(crossref):
    """A record that names itself in `update-to` is the work being updated, even
    with `updated-by` and the title cue absent."""
    doi = "10.1016/j.adengl.2021.11.027"
    m = dict(_CROSSREF_WORKS[doi])
    del m["updated-by"]
    m["title"] = ["RF - Should Striae be Considered a Predisposing Factor"]
    crossref[doi.lower()] = m
    r = litrev.verify_dois([doi])[doi]
    assert r["retracted"] is True and [x["type"] for x in r["updates"]] == ["withdrawal"]


def test_verify_dois_keeps_an_expression_of_concern_apart_from_a_retraction(crossref):
    """An expression of concern warns; it does not withdraw the paper."""
    doi = "10.1016/j.lungcan.2003.10.006"
    r = litrev.verify_dois([doi])[doi]
    assert r["retracted"] is False and r["concern"] is True
    assert [x["type"] for x in r["updates"]] == ["expression_of_concern"], "one notice, listed once"


def test_verify_dois_names_a_notice_as_a_notice_not_as_a_retracted_work(crossref):
    doi = "10.1126/science.1124926"  # the editorial retraction of the Hwang papers
    r = litrev.verify_dois([doi])[doi]
    assert r["retracted"] is False and r["updates"] == []
    assert {(x["type"], x["doi"]) for x in r["notice_for"]} == {
        ("retraction", "10.1126/science.1094515"),
        ("retraction", "10.1126/science.1112286"),
    }


def test_verify_dois_passes_a_clean_record(crossref):
    doi = "10.1145/3292500.3330701"
    r = litrev.verify_dois([doi])[doi]
    assert r["ok"] is True and r["retracted"] is False and r["concern"] is False
    assert r["updates"] == [] and r["notice_for"] == []


def test_semantic_scholar_is_asked_only_with_a_key_and_never_gets_the_contact(monkeypatch):
    """Keyless Semantic Scholar calls answer 429 (CHANGELOG 0.9.0; re-probed
    2026-12-16: 6 of 6). Without S2_API_KEY the resolver must not spend a
    request and a retry on it; with one, the key rides in `x-api-key`, never in
    the URL, and the contact address stays with Crossref and doi.org."""
    import email.message
    import io
    import json
    import urllib.error

    seen = []

    def urlopen(req, timeout=None):
        seen.append(req)
        if "x-api-key" not in {k.lower() for k in req.headers}:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", email.message.Message(), None)
        return io.BytesIO(json.dumps({"externalIds": {"DOI": "10.5555/published"}}).encode())

    monkeypatch.setattr(litrev.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("LITREVIEW_CONTACT_EMAIL", "someone@example.org")
    monkeypatch.delenv("S2_API_KEY", raising=False)
    assert litrev._s2_published_doi("1706.03762") is None
    assert seen == [], "a keyless request went to Semantic Scholar"

    monkeypatch.setenv("S2_API_KEY", "k3y")
    assert litrev._s2_published_doi("1706.03762") == "10.5555/published"
    (req,) = seen
    headers = {k.lower(): v for k, v in req.header_items()}
    assert headers["x-api-key"] == "k3y" and "k3y" not in req.full_url
    assert "someone@example.org" not in headers.get("user-agent", "")


# ── bib-audit: a retracted or withdrawn work is reported ────────────────────


def test_crossref_record_carries_the_updates_on_the_work():
    rec = bibaudit._crossref_record(_CROSSREF_WORKS["10.1126/science.1094515"])
    kinds = {(x["type"], x["doi"]) for x in rec["extra"]["updates"]}
    assert ("retraction", "10.1126/science.1124926") in kinds
    assert ("expression_of_concern", "10.1126/science.1124185") in kinds
    notice = bibaudit._crossref_record(_CROSSREF_WORKS["10.1126/science.1124926"])
    assert notice["extra"]["updates"] == [], "a notice's `update-to` is about other works"


def _hwang_web(web):
    """Crossref knows the Hwang 2004 paper (retracted 2006) and Science's name."""
    return web([
        ("api.crossref.org/journals/0036-8075/works", {"message": {"items": [{"container-title": ["Science"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}}),
    ])


_HWANG_BIB = (
    "@article{h, author = {Hwang, Woo Suk and Ryu, Young June and Park, Jong Hyuk and others},"
    " title = {Evidence of a Pluripotent Human Embryonic Stem Cell Line Derived from a Cloned Blastocyst},"
    " journal = {Science}, year = 2004, volume = 303, number = 5664, pages = {1669--1674},"
    " doi = {10.1126/science.1094515}}\n"
)


def test_audit_reports_a_retracted_work_and_again_on_a_cached_run(web, tmp_path):
    _hwang_web(web)
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB)
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)

    def flagged(summary):
        return [x for n in summary["notices"] for x in n["notices"] if x.startswith("retracted")]

    assert flagged(first) and "10.1126/science.1124926" in flagged(first)[0], first["notices"]
    assert second["status"] == {"cached": 1} and flagged(second) == flagged(first)
    assert any("expression of concern" in x for n in first["notices"] for x in n["notices"])


# ── pdf-explore: inputs, cache keys, outline errors, assembly gaps, cache trust ──


@pytest.mark.parametrize("helper", ["pdf_pages", "pdf_images", "pdf_tables", "pdf_outline"])
def test_pdf_helpers_refuse_a_directory_and_write_nothing(monkeypatch, tmp_path, helper):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "folder.pdf").mkdir()
    kwargs = {"mode": "image"} if helper == "pdf_pages" else {}
    with pytest.raises(IsADirectoryError, match="not a file"):
        getattr(pdfx, helper)(str(tmp_path / "folder.pdf"), **kwargs)
    assert not (tmp_path / ".cache").exists(), "a cache was created for a directory"


@pytest.mark.parametrize("helper", ["pdf_pages", "pdf_images", "pdf_tables", "pdf_outline"])
def test_pdf_helpers_raise_for_a_missing_file(monkeypatch, tmp_path, helper):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        getattr(pdfx, helper)(str(tmp_path / "absent.pdf"))


def test_pdf_cache_dirs_take_a_file_name_that_is_not_utf8(monkeypatch, tmp_path):
    import hashlib
    import os

    monkeypatch.chdir(tmp_path)
    try:
        odd = tmp_path / os.fsdecode(b"paper-\xff.pdf")
        odd.write_bytes(b"%PDF-1.4\n")
    except (OSError, UnicodeError):
        pytest.skip("this file system refuses non-UTF-8 names")
    work = pdfx.pdf_work_dir(str(odd), "scan")
    assert os.path.isdir(work) and os.fsencode(str(odd)) == bytes(odd)

    plain = tmp_path / "paper.pdf"
    plain.write_bytes(b"%PDF-1.4\n")
    sha8 = hashlib.sha1(str(plain).encode()).hexdigest()[:8]
    assert os.path.basename(os.path.dirname(os.path.dirname(pdfx.pdf_work_dir(str(plain), "scan")))).startswith(
        sha8 + "-"
    ), "the cache key of a valid name must not change (existing caches stay valid)"


class _LockedPdfium:
    """Stands in for pypdfium2 where it is not installed: opening any file fails
    the way PDFium reports a password-protected one (pypdfium2 5.15.2)."""

    class PdfiumError(RuntimeError):
        pass

    def PdfDocument(self, path, password=None):
        raise self.PdfiumError("Failed to load document (PDFium: Incorrect password error).")


def test_pdf_outline_reports_a_locked_file_instead_of_no_outline(monkeypatch, tmp_path):
    import sys

    locked = tmp_path / "locked.pdf"
    locked.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setitem(sys.modules, "pypdfium2", _LockedPdfium())
    with pytest.raises(ValueError, match="password"):
        pdfx.pdf_outline(str(locked))


def test_pdf_outline_without_a_parser_says_so_instead_of_no_outline(monkeypatch, tmp_path):
    import sys

    doc = tmp_path / "doc.pdf"
    doc.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setitem(sys.modules, "pypdfium2", None)
    monkeypatch.setitem(sys.modules, "fitz", None)
    with pytest.raises(ImportError, match="pypdfium2"):
        pdfx.pdf_outline(str(doc))


def _parsed(n):
    return [{"page": p, "text": f"text {p}", "n_chars": 6, "image_path": None} for p in range(1, n + 1)]


def test_assemble_helpers_name_the_pages_no_subagent_returned(monkeypatch, capsys):
    monkeypatch.setattr(pdfx, "pdf_pages", lambda path, mode="auto", pages=None, dpi=100, cache=True: _parsed(4))
    scan = pdfx.pdf_scan_assemble("doc.pdf", [{"page": 1, "score": 0.9}, {"page": 3, "score": 0.1}])
    assert scan["missing_pages"] == [2, 4]
    mapped = pdfx.pdf_map_assemble("doc.pdf", [{"page": 2, "text": "x"}])
    assert mapped["missing_pages"] == [1, 3, 4]
    rows = pdfx.pdf_extract_assemble([{"page": 1, "data": {}}], path="doc.pdf")
    assert [(r["page"], bool(r["error"])) for r in rows] == [(1, False), (2, True), (3, True), (4, True)]
    pdfx.pdf_outline_assemble([{"page": 1, "section_headings": ["1 Intro"]}], n_pages=3)
    assert "2, 3" in capsys.readouterr().out


def test_pdf_scan_cost_does_not_report_unseen_tokens_as_zero(monkeypatch):
    monkeypatch.setattr(pdfx, "pdf_pages", lambda path, mode="auto", pages=None, dpi=100, cache=True: _parsed(2))
    usage = pdfx.pdf_scan_cost(pdfx.pdf_scan_assemble("doc.pdf", [{"page": 1, "score": 1}]))
    assert usage["input_tokens"] is None and usage["output_tokens"] is None and usage["n_calls"] == 1
    rows = pdfx.pdf_scan_cost(pdfx.pdf_extract_assemble([{"page": 1, "data": {}}, {"page": 2, "error": "x"}]))
    assert rows == {"input_tokens": None, "output_tokens": None, "n_calls": 2, "n_errors": 1}


def test_pdf_work_files_never_write_through_a_planted_symlink(monkeypatch, tmp_path):
    import os

    monkeypatch.chdir(tmp_path)
    doc = tmp_path / "doc.pdf"
    doc.write_bytes(b"%PDF-1.4\n")
    victim = tmp_path / "victim.txt"
    victim.write_text("precious")
    work = pdfx.pdf_work_dir(str(doc), "scan")
    os.symlink(victim, os.path.join(work, "p0001_0001.txt"))
    _hdr, p_open, p_close, _qo, _qc = pdfx.pdf_prompt_blocks("x")
    (item,) = pdfx._pdf_prepare_items(str(doc), _parsed(1), "scan", p_open, p_close, 1, 100)
    assert victim.read_text() == "precious"
    assert not os.path.islink(item["text_file"])
    with open(item["text_file"]) as fh:
        assert "text 1" in fh.read()


def test_a_cached_file_is_ours_only_when_this_kernel_wrote_it(monkeypatch, tmp_path):
    """The trust check behind every reused render: a file planted under a cache
    name, a symlink, or a file edited after it was written is not ours."""
    import os

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    d = tmp_path / "cache"
    d.mkdir()
    planted = d / "p001.png"
    planted.write_bytes(b"planted")
    assert not pdfx._pdf_trusted(str(planted))
    ours = d / "p002.png"
    pdfx._pdf_store(str(ours), b"rendered")
    assert pdfx._pdf_trusted(str(ours))
    ours.write_bytes(b"edited")
    assert not pdfx._pdf_trusted(str(ours))
    pdfx._pdf_store(str(ours), b"rendered")
    os.replace(ours, d / "moved.png")
    os.symlink(d / "moved.png", ours)
    assert not pdfx._pdf_trusted(str(ours)), "a symlink is never ours"
    key = tmp_path / "xdg" / "ccsci" / "pdf-explore.key"
    assert key.exists() and (os.name != "posix" or (key.stat().st_mode & 0o077) == 0)


# ── bib-audit: an entry's own DOI is looked up, at its registration agency ──
# The audit strips DOIs from its output; it must read them before it does. Each
# DOI goes to its registration agency (doi.org's doiRA lookup): Crossref,
# DataCite, or — any other agency — doi.org's word that it exists.

_RA = u.load_json(u.REPO_ROOT / "tests" / "fixtures" / "doi_agencies.json")


def _doi_audit(web, tmp_path, bib_text, extra_routes=()):
    """Audit one entry against recorded doiRA, Crossref and DataCite answers;
    Crossref's bibliographic search finds nothing, so only the DOI can settle it."""
    hwang = _CROSSREF_WORKS["10.1126/science.1094515"]
    w = web([
        *extra_routes,
        *((f"doi.org/doiRA/{d}", body) for d, body in _RA["doiRA"].items()),
        *((f"api.datacite.org/dois/{d}", body) for d, body in _RA["datacite"].items()),
        ("api.crossref.org/journals/0036-8075/works", {"message": {"items": [{"container-title": ["Science"]}]}}),
        ("api.crossref.org/works?filter=doi:10.1126/science.1094515", {"message": {"items": [hwang]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ])
    bib = tmp_path / "refs.bib"
    bib.write_text(bib_text)
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    notes = [x for n in s["notices"] + s["queue"] for x in n["notices"]]
    return s, notes, w.urls


def test_audit_looks_an_entry_up_by_its_own_crossref_doi(web, tmp_path):
    s, _notes, urls = _doi_audit(
        web,
        tmp_path,
        "@article{h, author = {Hwang, Woo Suk and Ryu, Young June and Park, Jong Hyuk and others},"
        " title = {Evidence of a pluripotent human embryonic stem cell line derived from a cloned blastocyst},"
        " journal = {Science}, year = 2004, doi = {10.1126/science.1094515}}\n",
    )
    assert any("api.crossref.org/works?filter=doi:10.1126/science.1094515" in x for x in urls), "the DOI was never looked up"
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_audit_routes_a_datacite_doi_to_datacite_not_crossref(web, tmp_path):
    s, notes, urls = _doi_audit(
        web,
        tmp_path,
        "@misc{z, author = {Cartaxo, Samuel Jorge Marques and Saboia, Filipe Fonseca and Pereira, Cauane Soares"
        " and Sousa, Joao Gabriel Pinheiro}, title = {{CaCO3-PINN}: A Standalone Process Simulator and {NumPy}"
        " Inference Engine for Calcium Carbonate Crystallization Fouling}, year = 2026, howpublished = {Zenodo},"
        " doi = {10.5281/zenodo.21221608}}\n",
    )
    assert any("api.datacite.org/dois/10.5281/zenodo.21221608" in x for x in urls), "DataCite was not asked"
    assert not any("api.crossref.org/works?filter=doi:10.5281" in x for x in urls), "a DataCite DOI was sent to Crossref"
    assert not any("crossref" in x.lower() for x in notes), notes
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_audit_flags_a_doi_that_names_another_work(web, tmp_path):
    _s, notes, _urls = _doi_audit(
        web,
        tmp_path,
        "@article{l, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning},"
        " journal = {Nature}, year = 2015, doi = {10.1126/science.1094515}}\n",
    )
    assert any("is another paper" in x for x in notes), notes


def test_audit_flags_a_doi_that_resolves_nowhere(web, tmp_path):
    _s, notes, urls = _doi_audit(
        web,
        tmp_path,
        "@article{n, author = {Doe, Jane}, title = {A paper that does not exist}, journal = {Nowhere},"
        " year = 2020, doi = {10.9999/definitely-not-a-doi}}\n",
    )
    assert any("10.9999/definitely-not-a-doi" in x and "does not resolve" in x for x in notes), notes
    assert not any("api.crossref.org/works?filter=doi:10.9999" in x for x in urls)


def test_audit_takes_another_agencys_doi_on_doi_orgs_word(web, tmp_path):
    _s, notes, urls = _doi_audit(
        web,
        tmp_path,
        "@book{j, author = {Tanaka, Taro}, title = {A book registered with JaLC}, publisher = {NDL},"
        " year = 1950, doi = {10.11501/3050478}}\n",
    )
    assert any("doi.org/doiRA/10.11501/3050478" in x for x in urls), "the agency was never asked"
    assert not any("10.11501/3050478" in x for x in notes), notes
    assert not any("api.crossref.org/works?filter=doi:10.11501" in x or "datacite.org/dois/10.11501" in x for x in urls)


# ── literature-review.resolve_published: only a published version of the same work ──
# Recorded lookups (tests/fixtures/resolve_published.json). The arXiv work's
# OpenAlex locations include re-uploads of the preprint on another server
# (Crossref posted-content), and a title search meets papers whose titles share
# most words ("… In Speech Separation") or match exactly (a book chapter by
# other authors). NeurIPS 2017 has no DOI, so the right answer is none.

_RESOLVE = u.load_json(u.REPO_ROOT / "tests" / "fixtures" / "resolve_published.json")["responses"]
_ATTENTION = {"title": "Attention Is All You Need", "arxiv": "1706.03762", "authors": ["Ashish Vaswani"], "year": 2017}


@pytest.fixture
def recorded(monkeypatch):
    """Serve the kernel's lookups from the recorded responses; an unrecorded URL
    is a miss. Returns the response table, which a test may edit."""
    import copy

    table = copy.deepcopy(_RESOLVE)

    def get(url, timeout=15, strict=False):
        return copy.deepcopy(table.get(url))

    monkeypatch.setattr(litrev, "litrev_openalex_get", get)
    monkeypatch.setattr(litrev, "litrev_get", get)
    monkeypatch.setattr(litrev, "_http_text", lambda url, timeout=15, accept=None, strict=False: None)
    monkeypatch.delenv("S2_API_KEY", raising=False)  # Semantic Scholar is never asked live
    return table


def test_resolve_published_does_not_take_a_reupload_of_the_preprint(recorded):
    r = litrev.resolve_published(_ATTENTION)
    assert not (r.get("doi") or "").startswith("10.65215/"), r
    assert "resolved_from" not in r, f"resolved to {r.get('doi')} — no published version has a DOI"


def test_resolve_published_does_not_take_a_paper_with_a_similar_title(recorded):
    search = "https://api.openalex.org/works?search=Attention%20Is%20All%20You%20Need&per-page=5&select=doi,title,primary_location,locations"
    arxiv_work = recorded[search]["results"][0]
    arxiv_work["locations"] = [
        loc for loc in arxiv_work["locations"] if "10.65215" not in (loc or {}).get("landing_page_url", "")
    ]
    r = litrev.resolve_published(_ATTENTION)
    assert "resolved_from" not in r, f"resolved to {r.get('doi')}, another work"


def test_resolve_published_still_finds_a_genuine_published_version(recorded):
    r = litrev.resolve_published({
        "title": "Deep Residual Learning for Image Recognition",
        "arxiv_id": "1512.03385",
        "authors": "Kaiming He; Xiangyu Zhang; Shaoqing Ren et al.",
        "year": 2015,
    })
    assert r["doi"] == "10.1109/cvpr.2016.90" and r["resolved_from"] == "openalex" and r["arxiv_id"] == "1512.03385"


_ZENODO_BIB = (
    "@misc{z, author = {Cartaxo, Samuel Jorge Marques and Saboia, Filipe Fonseca and Pereira, Cauane Soares"
    " and Sousa, Joao Gabriel Pinheiro}, title = {{CaCO3-PINN}: A Standalone Process Simulator and {NumPy}"
    " Inference Engine for Calcium Carbonate Crystallization Fouling}, year = 2026, howpublished = {Zenodo},"
    " doi = {10.5281/zenodo.21221608}}\n"
)


def _written(tmp_path):
    """The audited entry's fields as the audit wrote them back."""
    return bibaudit.parse_bib((tmp_path / "refs.bib").read_text())["entries"][0]["fields"]


def test_a_datacite_record_that_agrees_settles_the_entry_as_written(web, tmp_path):
    before = {k: v for k, v in bibaudit.parse_bib(_ZENODO_BIB)["entries"][0]["fields"].items() if k != "doi"}
    s, notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB)
    assert s["status"] == {"verified": 1} and not s["queue"], (s["status"], notes)
    assert _written(tmp_path) == before, "DataCite metadata was applied to the entry"


def test_a_later_versions_year_on_datacite_is_never_applied(web, tmp_path):
    import copy

    later = copy.deepcopy(_RA["datacite"]["10.5281/zenodo.21221608"])
    later["data"]["attributes"]["publicationYear"] = 2027
    s, _notes, _urls = _doi_audit(
        web, tmp_path, _ZENODO_BIB, extra_routes=[("api.datacite.org/dois/10.5281/zenodo.21221608", later)]
    )
    assert _written(tmp_path)["year"] == "2026"
    assert s["status"] == {"verified": 1}, s["status"]  # its own DataCite DOI settles it as written


def test_a_doi_another_agency_holds_does_not_settle_the_entry(web, tmp_path):
    s, _notes, _urls = _doi_audit(
        web,
        tmp_path,
        "@article{j, author = {Tanaka, Taro}, title = {An article registered with JaLC}, journal = {Some Journal},"
        " year = 1950, doi = {10.11501/3050478}}\n",
    )
    assert "verified" not in s["status"] and "corrected" not in s["status"], s["status"]


# ── bib-audit: a DataCite DOI settles only an entry no source knows ─────────
# Its confirmation may turn one outcome only — queued because no source knows
# the entry — into verified, and never past a slot check, an identity failure,
# a source outage, a mangled author list or a near-miss title.

_ZENODO = "10.5281/zenodo.21221608"
_ZENODO_AUTHORS = (
    "Cartaxo, Samuel Jorge Marques and Saboia, Filipe Fonseca and Pereira, Cauane Soares"
    " and Sousa, Joao Gabriel Pinheiro"
)
_ZENODO_TITLE = (
    "{CaCO3-PINN}: A Standalone Process Simulator and {NumPy} Inference Engine for Calcium Carbonate"
    " Crystallization Fouling"
)


def _cache_entries(summary):
    import json
    from pathlib import Path

    return list(json.loads((Path(summary["state"]) / "cache.json").read_text())["entries"].values())


def _seen(summary):
    """The cache's store: each entry's identifiers, level, open failures and incomplete-run count."""
    import json
    from pathlib import Path

    return list(json.loads((Path(summary["state"]) / "cache.json").read_text())["store"].values())


def test_a_datacite_confirmation_is_recorded_without_datacites_metadata(web, tmp_path):
    s, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB)
    (c,) = _cache_entries(s)
    assert s["status"] == {"verified": 1} and c["confirmed_by"] == f"datacite:{_ZENODO}" and c["record"] == ""


def test_datacite_does_not_override_a_journal_slot_held_by_another_work(web, tmp_path):
    hwang = _CROSSREF_WORKS["10.1126/science.1094515"]
    s, _notes, _urls = _doi_audit(
        web,
        tmp_path,
        f"@article{{s, author = {{{_ZENODO_AUTHORS}}}, title = {{{_ZENODO_TITLE}}}, journal = {{Science}},"
        f" year = 2026, volume = 303, pages = {{1669--1674}}, doi = {{{_ZENODO}}}}}\n",
        extra_routes=[("query.bibliographic=Science 303 1669", {"message": {"items": [hwang]}})],
    )
    assert s["queue"] and "belongs to another work" in s["queue"][0]["problem"], s["queue"]
    assert "verified" not in s["status"]


def test_datacite_does_not_override_another_publication_of_the_work(web, tmp_path):
    book = _cr_item(
        "10.9999/a-book", "book", _ZENODO_TITLE.replace("{", "").replace("}", ""),
        ["Samuel Jorge Marques Cartaxo", "Filipe Fonseca Saboia"], 2026,
    )
    s, _notes, _urls = _doi_audit(
        web,
        tmp_path,
        f"@article{{o, author = {{{_ZENODO_AUTHORS}}}, title = {{{_ZENODO_TITLE}}}, journal = {{Some Journal}},"
        f" year = 2026, doi = {{{_ZENODO}}}}}\n",
        extra_routes=[("api.crossref.org/works?rows", {"message": {"items": [book]}})],
    )
    assert s["status"] == {"unconfirmed": 1}, s["status"]


def test_datacite_does_not_settle_an_entry_whose_eprint_is_another_paper(web, tmp_path):
    other = {
        "id": "10.48550/arxiv.1706.03762",
        "attributes": {
            "titles": [{"title": "Attention Is All You Need"}],
            "creators": [{"familyName": "Vaswani", "givenName": "Ashish"}],
            "publicationYear": 2017,
            "dates": [{"dateType": "Submitted", "date": "2017-06-12"}],
        },
    }
    s, _notes, _urls = _doi_audit(
        web,
        tmp_path,
        _ZENODO_BIB.replace("howpublished = {Zenodo},", "howpublished = {Zenodo}, eprint = {1706.03762}, archiveprefix = {arXiv},"),
        extra_routes=[("doi:(10.48550/arxiv.1706.03762", {"data": [other]})],
    )
    assert "verified" not in s["status"], s["status"]
    assert any("is another paper" in x for q in s["queue"] for x in q["notices"]), s["queue"]


def test_an_entrys_own_datacite_record_settles_it_whatever_other_sources_do(web, tmp_path, monkeypatch):
    routes = [
        *((f"doi.org/doiRA/{d}", b) for d, b in _RA["doiRA"].items()),
        *((f"api.datacite.org/dois/{d}", b) for d, b in _RA["datacite"].items()),
    ]
    _refusing(web, monkeypatch, routes, ["api.crossref.org"], code=503)
    monkeypatch.setattr(
        bibaudit, "time", __import__("types").SimpleNamespace(sleep=lambda s: None, time=__import__("time").time)
    )
    s = _audit_text(tmp_path, _ZENODO_BIB)
    assert s["status"] == {"verified": 1} and s["levels"] == {"final": 1}, s["status"]  # no search is needed


def test_datacite_does_not_settle_a_mangled_author_list(web, tmp_path):
    import copy

    rec = copy.deepcopy(_RA["datacite"][_ZENODO])
    rec["data"]["attributes"]["creators"] = [
        {"familyName": n, "givenName": "A.", "nameType": "Personal"} for n in ("Garnier", "Simon", "Ross", "Noam")
    ]
    s, _notes, _urls = _doi_audit(
        web,
        tmp_path,
        _ZENODO_BIB.replace(_ZENODO_AUTHORS, "{Garnier} and {Simon} and {Ross} and {Noam}"),
        extra_routes=[(f"api.datacite.org/dois/{_ZENODO}", rec)],
    )
    assert "verified" not in s["status"] and s["queue"], s["status"]


def test_datacite_settles_a_near_miss_title_as_written(web, tmp_path):
    s, _notes, _urls = _doi_audit(
        web, tmp_path, _ZENODO_BIB.replace(" for Calcium Carbonate Crystallization Fouling", "")
    )
    assert s["status"] == {"verified": 1} and "Fouling" not in _written(tmp_path)["title"], s["status"]


def test_two_entries_sharing_a_concept_doi_in_different_years_stay_two(web, tmp_path):
    s, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB + _ZENODO_BIB.replace("{z,", "{z2,").replace("2026", "2025"))
    assert s["entries_out"] == 2 and s["status"] == {"verified": 2}, s["status"]


def test_a_later_versions_year_never_reaches_the_cache(web, tmp_path):
    import copy
    import json

    later = copy.deepcopy(_RA["datacite"][_ZENODO])
    later["data"]["attributes"]["publicationYear"] = 2027
    s, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB, extra_routes=[(f"api.datacite.org/dois/{_ZENODO}", later)])
    assert "2027" not in json.dumps(_cache_entries(s)) and _written(tmp_path)["year"] == "2026"


def test_a_datacite_doi_given_on_review_confirms_but_never_rewrites(web, tmp_path):
    """A review answer naming a DataCite DOI may confirm the entry, never rewrite
    it: a record of another work leaves the entry queued as it was."""
    _doi_audit(web, tmp_path, "@misc{w, author = {Nobody, A.}, title = {Some wrong title}, year = 2019, howpublished = {Zenodo}}\n")
    bibaudit.resolve(tmp_path / "refs.bib", "w", doi=_ZENODO, note="the Zenodo record")
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    f = _written(tmp_path)
    assert f["title"] == "Some wrong title" and f["author"] == "Nobody, A." and f["year"] == "2019", f
    assert "verified" not in s["status"], s["status"]


def test_a_datacite_doi_given_on_review_never_takes_a_later_versions_year(web, tmp_path):
    import copy

    later = copy.deepcopy(_RA["datacite"][_ZENODO])
    later["data"]["attributes"]["publicationYear"] = 2027
    route = [(f"api.datacite.org/dois/{_ZENODO}", later)]
    _doi_audit(web, tmp_path, _ZENODO_BIB.replace(f", doi = {{{_ZENODO}}}", ""), extra_routes=route)
    bibaudit.resolve(tmp_path / "refs.bib", "z", doi=_ZENODO, note="the concept record")
    bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert _written(tmp_path)["year"] == "2026"


def test_a_new_version_naming_its_predecessor_is_not_a_notice():
    """Crossref puts `new_version`/`new_edition` on the new work's `update-to`:
    that work is not a notice about its predecessor."""
    m = {
        "DOI": "10.5555/v2",
        "type": "journal-article",
        "title": ["A work"],
        "update-to": [{"DOI": "10.5555/v1", "type": "new_version", "updated": {"date-parts": [[2024, 1, 2]]}}],
    }
    assert litrev.crossref_updates(m)["notice_for"] == []
    assert bibaudit.crossref_updates(m)[1] == []
    m["update-to"][0]["type"] = "retraction"
    assert litrev.crossref_updates(m)["notice_for"] and bibaudit.crossref_updates(m)[1]


# ── bib-audit: cached entries' update marks are re-read every 30 days ───────
# A paper retracted after its first audit must still be reported. Run 1 sees
# the Hwang record as it stood before its retraction (the recorded one with its
# update marks removed); run 2 sees it today.


def _hwang_unretracted():
    m = dict(_CROSSREF_WORKS["10.1126/science.1094515"])
    del m["updated-by"]
    return m


def _hwang_routes(record):
    return [
        ("doi.org/doiRA/10.1126/science.1094515", _RA["doiRA"]["10.1126/science.1094515"]),
        ("api.crossref.org/journals/0036-8075/works", {"message": {"items": [{"container-title": ["Science"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": [record]}}),
    ]


def _age_update_checks(summary, days):
    """Backdate every cached entry's last update-mark check (removing it when
    `days` is None: an entry cached before the field existed)."""
    import datetime
    import json
    from pathlib import Path

    path = Path(summary["state"]) / "cache.json"
    cache = json.loads(path.read_text())
    for c in cache["entries"].values():
        if days is None:
            c.pop("updates_checked", None)
        else:
            c["updates_checked"] = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    path.write_text(json.dumps(cache))


def _first_audit(web, tmp_path):
    web(_hwang_routes(_hwang_unretracted()))
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB)
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert not any(x.startswith("retracted") for n in first["notices"] for x in n["notices"])
    return bib, first


@pytest.mark.parametrize("age", [31, None], ids=["checked-31-days-ago", "never-checked"])
def test_a_retraction_after_the_first_audit_is_reported_once_due(web, tmp_path, age):
    import datetime

    bib, first = _first_audit(web, tmp_path)
    _age_update_checks(first, age)
    w = web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert second["status"] == {"cached": 1}
    assert any(x.startswith("retracted") for n in second["notices"] for x in n["notices"]), second["notices"]
    assert any("filter=doi:10.1126/science.1094515" in x for x in w.urls)
    (c,) = _cache_entries(second)
    assert c["updates_checked"] == datetime.date.today().isoformat()
    assert any(x.startswith("retracted") for x in c["update_notices"])


def test_a_recently_checked_entry_is_not_asked_again(web, tmp_path):
    bib, first = _first_audit(web, tmp_path)
    _age_update_checks(first, 3)
    w = web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert second["status"] == {"cached": 1}
    assert not any("api.crossref.org/works?filter" in x for x in w.urls), w.urls


def test_a_failed_update_recheck_leaves_the_cache_as_it_was_and_says_so(web, tmp_path, monkeypatch):
    bib, first = _first_audit(web, tmp_path)
    _age_update_checks(first, 31)
    (before,) = _cache_entries(first)
    _refusing(web, monkeypatch, _hwang_routes(None), ["api.crossref.org/works?filter"])  # a 404 would be an answer
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    (after,) = _cache_entries(second)
    assert after.get("updates_checked") == before.get("updates_checked")
    assert after.get("update_notices") == before.get("update_notices")
    assert second["update_recheck"]["failed"] == 1 and "retried next run" in second["update_recheck"]["note"]


def test_an_offline_run_skips_the_update_recheck_and_says_so(web, tmp_path):
    bib, first = _first_audit(web, tmp_path)
    _age_update_checks(first, 31)
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False, offline=True)
    assert second["update_recheck"]["due"] == 1 and "offline" in second["update_recheck"]["note"]


def test_an_entry_without_a_crossref_doi_is_not_rechecked(web, tmp_path):
    first, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB)
    _age_update_checks(first, None)
    _s, _notes, urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    assert not any("api.crossref.org/works?filter" in x for x in urls), urls


# ── round-2 review: resolve_published identity, notices, refusals, re-check age ──

_HE = {
    "title": "Deep Residual Learning for Image Recognition",
    "arxiv_id": "1512.03385",
    "authors": "Kaiming He; Xiangyu Zhang; Shaoqing Ren et al.",
    "year": 2015,
}


def _cr_message(doi, title, family, year, kind="journal-article", **kw):
    return {"message": {"DOI": doi, "type": kind, "title": [title], "author": [{"family": family}],
                        "published": {"date-parts": [[year]]}, **kw}}


def test_resolve_published_needs_the_same_title_not_a_similar_one(recorded):
    """Same first author, title extended by a subtitle: another work."""
    url = "https://api.crossref.org/works/10.1109/cvpr.2016.90"
    recorded[url] = _cr_message("10.1109/cvpr.2016.90", "Deep Residual Learning for Image Recognition: A Survey", "He", 2016)
    assert "resolved_from" not in litrev.resolve_published(_HE)


def test_resolve_published_never_resolves_a_record_without_title_or_authors(recorded):
    for missing in ("title", "authors"):
        r = litrev.resolve_published({k: v for k, v in _HE.items() if k != missing})
        assert "resolved_from" not in r, (missing, r)


def test_resolve_published_rejects_a_notice_and_a_record_dated_before_the_preprint(recorded):
    url = "https://api.crossref.org/works/10.1109/cvpr.2016.90"
    base = _cr_message("10.1109/cvpr.2016.90", _HE["title"], "He", 2016)
    recorded[url] = {"message": {**base["message"], "update-to": [{"DOI": "10.5555/x", "type": "retraction"}]}}
    assert "resolved_from" not in litrev.resolve_published(_HE), "a notice was taken"
    recorded[url] = _cr_message("10.1109/cvpr.2016.90", _HE["title"], "He", 2012)
    assert "resolved_from" not in litrev.resolve_published(_HE), "a record from years before was taken"


def test_resolve_published_skips_a_location_marked_as_a_submitted_version(recorded):
    work = "https://api.openalex.org/works/doi:10.48550/arXiv.1512.03385?select=doi,title,primary_location,locations"
    search = "https://api.openalex.org/works?search=Deep%20Residual%20Learning%20for%20Image%20Recognition&per-page=5&select=doi,title,primary_location,locations"
    recorded[search] = {"results": []}
    recorded[work] = {"doi": "https://doi.org/10.48550/arxiv.1512.03385", "title": _HE["title"], "locations": [
        {"landing_page_url": "https://doi.org/10.1109/cvpr.2016.90", "version": "submittedVersion"}]}
    assert "resolved_from" not in litrev.resolve_published(_HE)


def test_resolve_published_reports_a_rejected_semantic_scholar_key(recorded, monkeypatch):
    import email.message
    import urllib.error

    def urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", email.message.Message(), None)

    monkeypatch.setattr(litrev.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("S2_API_KEY", "revoked")
    r = litrev.resolve_published({**_ATTENTION, "arxiv_id": "1706.03762"})
    assert any("Semantic Scholar" in x and "403" in x for x in r.get("resolver_errors", [])), r


def test_a_notice_titled_retracted_is_not_itself_retracted(crossref):
    doi = "10.5555/notice"
    crossref[doi] = {"DOI": doi, "type": "journal-article", "title": ["RETRACTED: A paper about something"],
                     "update-to": [{"DOI": "10.5555/paper", "type": "retraction"}]}
    r = litrev.verify_dois([doi])[doi]
    assert r["retracted"] is False and r["notice_for"]


def test_bib_audit_reads_the_publishers_retracted_title_when_marks_are_missing():
    m = {"DOI": "10.5555/p", "type": "journal-article", "title": ["RETRACTED: A paper"]}
    assert bibaudit.update_notices(bibaudit._crossref_record(m))[0].startswith("retracted")
    m["update-to"] = [{"DOI": "10.5555/other", "type": "retraction"}]
    assert bibaudit.update_notices(bibaudit._crossref_record(m)) == [], "a notice titled so is not pulled"


def test_changes_md_lists_a_retracted_work_in_its_own_section(web, tmp_path):
    from pathlib import Path

    _hwang_web(web)
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB)
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    text = (Path(s["state"]) / "changes.md").read_text()
    section = text.split("### Retracted, withdrawn or under an expression of concern", 1)
    assert len(section) == 2 and "retracted:" in section[1].split("###", 1)[0], text


def test_a_failed_url_counts_as_missed_for_every_entry_that_asks_it():
    """The memo answers a second asker of a URL that failed: it must learn the
    failure too, or one of two entries on a DOI settles as if Crossref answered."""
    net = bibaudit.Net()
    net.down.add("api.crossref.org")
    for _ in range(2):
        net.begin()
        net.get("https://api.crossref.org/works?filter=doi:10.5555/x")
        assert net.missed()


def test_a_refusal_that_is_not_a_404_leaves_the_entry_unchecked(web, tmp_path, monkeypatch):
    import email.message
    import urllib.error

    w = web([("api.crossref.org/works?rows", {"message": {"items": []}})])

    def refusing(req, timeout=None):
        if "api.crossref.org/works?" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", email.message.Message(), None)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", refusing)
    bib = tmp_path / "refs.bib"
    bib.write_text("@article{x, author = {Doe, Jane}, title = {A paper behind a bot wall}, journal = {J}, year = 2020}\n")
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["status"] == {"unchecked": 1}, s["status"]


def test_marks_read_from_the_http_cache_are_dated_by_their_age(web, tmp_path):
    import datetime
    import json
    import time

    routes = _hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"])
    web(routes)
    url = "https://api.crossref.org/works?filter=doi:10.1126/science.1094515&rows=40"
    path = bibaudit.Net()._cache_path(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}})
    path.write_text(json.dumps({"t": time.time() - 20 * 86400, "url": url, "body": body}))
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB)
    (c,) = _cache_entries(bibaudit.audit(bib, run_tidy=False, run_validate=False))
    assert c["updates_checked"] == (datetime.date.today() - datetime.timedelta(days=20)).isoformat()


def test_a_doi_another_agency_holds_is_not_due_for_a_crossref_recheck(web, tmp_path):
    _doi_audit(web, tmp_path, _ZENODO_BIB)
    _s, _notes, urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    assert not any("doi.org/doiRA" in x for x in urls), "doi.org asked again about a DataCite DOI"
    offline = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, offline=True)
    assert offline["update_recheck"]["due"] == 0


def test_identifiers_in_a_url_are_read_before_the_url_is_stripped(web, tmp_path):
    w = web([])
    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@misc{a, author = {Vaswani, Ashish}, title = {Attention Is All You Need}, year = 2017,"
        " url = {https://arxiv.org/abs/1706.03762}}\n"
    )
    bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert any("10.48550/arxiv.1706.03762" in x for x in w.urls), "the arXiv id in the URL was never looked up"


# ── round 3: a lookup that met any failure settles nothing ──────────────────


def _refusing(web, monkeypatch, routes, refuse, html=False, code=403):
    """Install `routes`, then refuse (HTTP `code`, or a bot-wall HTML page) every
    URL that contains one of the `refuse` fragments."""
    import email.message
    import io
    import urllib.error

    w = web(routes)

    def urlopen(req, timeout=None):
        if any(fr in req.full_url for fr in refuse):
            if html:

                class _Page(io.BytesIO):
                    headers = email.message.Message()

                return _Page(b"<!DOCTYPE html><html><body>Checking your browser</body></html>")
            raise urllib.error.HTTPError(req.full_url, code, "Refused", email.message.Message(), None)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", urlopen)
    return w


def _clear_http_cache():
    import shutil

    shutil.rmtree(bibaudit.Net().cache_dir / "http", ignore_errors=True)


def test_a_refusal_leaves_any_outcome_unchecked_and_uncached(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, [], ["http"])
    bib = tmp_path / "refs.bib"
    bib.write_text("@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n")
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert first["status"] == {"unchecked": 1}, first["status"]
    # never settled, so never cached: the second run looks it up again, fails again, and queues it
    assert second["status"] == {"queued": 1} and "two runs in a row" in second["queue"][0]["problem"], second


def test_a_memoised_search_that_failed_leaves_every_asker_unchecked(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, [], ["api.crossref.org/works?rows"])
    entry = "@article{%s, author = {Doe, Jane}, title = {A paper behind a wall}, journal = {J}, year = 2020}\n"
    bib = tmp_path / "refs.bib"
    bib.write_text(entry % "a" + entry % "b")
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["status"] == {"unchecked": 2}, s["status"]


def test_a_failed_prefetch_leaves_its_entry_unchecked(web, tmp_path, monkeypatch):
    _refusing(
        web,
        monkeypatch,
        [
            ("doi.org/doiRA/10.1126/science.1094515", _RA["doiRA"]["10.1126/science.1094515"]),
            ("api.crossref.org/works?rows", {"message": {"items": []}}),
        ],
        ["works?filter=doi:10.1126"],
    )
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB)
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["status"] == {"unchecked": 1}, s["status"]


def test_a_bot_wall_page_is_a_refusal_not_an_answer(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, [], ["api.crossref.org/works?rows"], html=True)
    bib = tmp_path / "refs.bib"
    bib.write_text("@article{x, author = {Doe, Jane}, title = {A paper behind a bot wall}, journal = {J}, year = 2020}\n")
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["status"] == {"unchecked": 1}, s["status"]


def test_the_agency_of_a_datacite_doi_is_remembered_from_its_first_audit(web, tmp_path):
    _doi_audit(web, tmp_path, _ZENODO_BIB)
    _clear_http_cache()
    _s, _notes, urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    assert not any("doi.org/doiRA" in x for x in urls), urls


def test_the_agency_found_by_a_recheck_is_remembered(web, tmp_path):
    import json
    from pathlib import Path

    first, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB)
    path = Path(first["state"]) / "cache.json"
    cache = json.loads(path.read_text())
    for c in cache["entries"].values():
        c.pop("doi_ra", None)  # a cache written before the field existed
    path.write_text(json.dumps(cache))
    _clear_http_cache()
    _s, _notes, urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    assert any("doi.org/doiRA" in x for x in urls), "the re-check never asked which agency holds the DOI"
    _clear_http_cache()
    _s, _notes, urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    assert not any("doi.org/doiRA" in x for x in urls), "the agency was asked again"


def test_a_doi_not_yet_registered_is_asked_about_again():
    assert bibaudit._doi_ra_for({"ids": {"doi": "10.9999/x"}}, {"ra": {"10.9999/x": "none"}}) is None
    assert bibaudit._doi_ra_for({"ids": {"doi": "10.9999/x"}}, {"ra": {"10.9999/x": "datacite"}}) == "datacite"


def test_the_agency_kept_is_that_of_the_doi_the_cache_keeps():
    """The cache keeps the record's DOI; the agency must be that DOI's, not the
    entry's own (a Zenodo DOI on an entry matched to a record with another DOI)."""
    res = {"record": {"source": "dblp", "doi": "10.1145/x"}, "ids": {"doi": "10.5281/zenodo.1"}}
    pre = {"ra": {"10.5281/zenodo.1": "datacite"}}
    assert bibaudit._doi_ra_for(res, pre) is None
    assert bibaudit._doi_ra_for({**res, "record": {"source": "crossref", "doi": "10.1145/x"}}, pre) == "crossref"


def test_a_recheck_reads_crossref_afresh_even_when_this_run_already_read_the_doi(web, tmp_path):
    """A due cached entry and a new entry on the same DOI: the new one's lookup
    reads a 20-day-old HTTP-cache copy, the re-check must still read Crossref now."""
    import json
    import time

    bib, first = _first_audit(web, tmp_path)
    _age_update_checks(first, 31)
    url = "https://api.crossref.org/works?filter=doi:10.1126/science.1094515&rows=40"
    path = bibaudit.Net()._cache_path(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    stale = json.dumps({"message": {"items": [_hwang_unretracted()]}})
    path.write_text(json.dumps({"t": time.time() - 20 * 86400, "url": url, "body": stale}))
    web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))
    bib.write_text(bib.read_text() + _HWANG_BIB.replace("{h,", "{h2,").replace("year = 2004", "year = 2004, note = {again}"))
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert any(x.startswith("retracted") for n in second["notices"] for x in n["notices"]), second["notices"]


def _crossref_answer(recorded, doi, message):
    recorded[f"https://api.crossref.org/works/{doi}"] = {"message": {"DOI": doi, "type": "journal-article", **message}}


@pytest.mark.parametrize(
    "title, authors, message",
    [
        (r"Schr\"odinger Cats in Vivo", r"Schr\"{o}dinger, Erwin",
         {"title": ["Schrödinger cats in vivo"], "author": [{"family": "Schrödinger"}]}),
        ("In vivo imaging & analysis", "Jane Doe",
         {"title": ["<i>In vivo</i> imaging &amp; analysis"], "author": [{"family": "Doe"}]}),
        ("Deep Learning: A Primer", "Jane Doe",
         {"title": ["Deep Learning"], "subtitle": ["A Primer"], "author": [{"family": "Doe"}]}),
    ],
    ids=["latex-accents", "crossref-markup", "crossref-subtitle"],
)
def test_the_same_title_survives_accents_markup_and_subtitles(recorded, title, authors, message):
    _crossref_answer(recorded, "10.5555/a", message)
    assert litrev._is_published_version("10.5555/a", title, authors, None)


def test_a_record_without_title_or_authors_asks_no_source(monkeypatch):
    """Nothing could show a candidate to be its work, so nothing is looked up."""

    def no_call(*a, **k):
        raise AssertionError("a source was asked")

    for name in ("litrev_openalex_get", "litrev_get", "_http_text", "_s2_published_doi"):
        monkeypatch.setattr(litrev, name, no_call)
    assert "resolved_from" not in litrev.resolve_published({"arxiv_id": "1512.03385"})
    assert "resolved_from" not in litrev.resolve_published({"title": "Deep Residual Learning", "arxiv_id": "1512.03385"})


# ── round 4: transliteration, every failure tracked and reported ────────────


@pytest.mark.parametrize(
    "latex, unicode",
    [
        (r"S{\o}rensen, Jens", "Sørensen"),
        (r"{\L}ukasiewicz, Jan", "Łukasiewicz"),
        (r"Gau{\ss}, Carl", "Gauß"),
        (r"{\AA}str{\"o}m, Karl", "Åström"),
        (r"{\AE}sop, A.", "Æsop"),
        (r"{\oe}uvre, B.", "Œuvre"),
        ("Dordevic, C.", "Đorđević"),
        ("Thorsson, D.", "Þórsson"),
    ],
)
def test_names_match_across_latex_and_letters_unicode_does_not_decompose(recorded, latex, unicode):
    _crossref_answer(recorded, "10.5555/n", {"title": ["A title"], "author": [{"family": unicode}]})
    assert litrev._is_published_version("10.5555/n", "A title", latex, None)


def test_a_crossref_subtitle_is_joined_unless_the_title_already_has_it_as_words(recorded):
    _crossref_answer(recorded, "10.5555/s", {"title": ["Neural Networks"], "subtitle": ["Net"], "author": [{"family": "Doe"}]})
    assert litrev._is_published_version("10.5555/s", "Neural Networks: Net", "Jane Doe", None)


def test_resolve_published_reports_a_network_failure(recorded, monkeypatch):
    import urllib.error

    def down(*a, **k):
        raise urllib.error.URLError("unreachable")

    monkeypatch.setattr(litrev, "_openalex_published_dois", down)
    r = litrev.resolve_published(_HE)
    assert any(x.startswith("openalex: URLError") for x in r.get("resolver_errors", [])), r
    monkeypatch.setattr(litrev, "_openalex_published_dois", lambda *a, **k: ["10.5555/c"])
    monkeypatch.setattr(litrev, "_is_published_version", lambda *a, **k: (_ for _ in ()).throw(OSError("reset")))
    r = litrev.resolve_published(_HE)
    assert any("checking 10.5555/c: OSError" in x for x in r.get("resolver_errors", [])), r


_ARXIV_ATTENTION = {
    "id": "10.48550/arxiv.1706.03762",
    "attributes": {
        "titles": [{"title": "Attention Is All You Need"}],
        "creators": [{"familyName": "Vaswani", "givenName": "Ashish"}],
        "publicationYear": 2017,
        "dates": [{"dateType": "Submitted", "date": "2017-06-12"}],
    },
}
_ARXIV_BIB = "@misc{v, author = {Vaswani, Ashish}, title = {Attention Is All You Need}, year = 2017, eprint = {%s}, archiveprefix = {arXiv}}\n"


def _audit_text(tmp_path, text, **kw):
    bib = tmp_path / "refs.bib"
    bib.write_text(text)
    return bibaudit.audit(bib, run_tidy=False, run_validate=False, **kw)


def test_a_failed_semantic_scholar_batch_leaves_its_entry_unchecked(web, tmp_path, monkeypatch):
    _refusing(
        web,
        monkeypatch,
        [("doi:(10.48550/arxiv.1706.03762", {"data": [_ARXIV_ATTENTION]})],
        ["api.semanticscholar.org"],
        code=400,  # a 403 is a refused key: dropped, and the source is then best-effort
    )
    monkeypatch.setenv("S2_API_KEY", "k")
    s = _audit_text(tmp_path, _ARXIV_BIB % "1706.03762")
    assert s["status"] == {"unchecked": 1}, s["status"]


def test_a_failed_openalex_name_batch_settles_and_caches_the_entry_at_once(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]), ["api.openalex.org"])
    first = _audit_text(tmp_path, _HWANG_BIB)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert set(first["status"]) <= {"verified", "corrected"} and second["status"] == {"cached": 1}, second["status"]
    assert any("author names not checked (api.openalex.org" in x for n in first["notices"] for x in n["notices"])


@pytest.mark.parametrize(
    "case",
    ["doiRA", "datacite", "arxiv-bare", "arxiv-pinned", "comma-doi"],
)
def test_every_batched_prefetch_failure_reaches_its_entry(web, tmp_path, monkeypatch, case):
    comma = "10.1002/abc,def"
    setups = {
        "doiRA": ([("api.crossref.org/works?", {"message": {"items": []}})], ["doi.org/doiRA"], _ZENODO_BIB),
        "datacite": ([("doi.org/doiRA/" + _ZENODO, _RA["doiRA"][_ZENODO])], ["api.datacite.org/dois/10.5281"], _ZENODO_BIB),
        "arxiv-bare": ([], ["api.datacite.org/dois?query=doi", "api.datacite.org/dois/10.48550"], _ARXIV_BIB % "1706.03762"),
        "arxiv-pinned": ([], ["export.arxiv.org/api/query?id_list"], _ARXIV_BIB % "1706.03762v5"),
        "comma-doi": (
            [("doi.org/doiRA/10.1002", [{"DOI": comma, "RA": "Crossref"}])],
            ["api.crossref.org/works/10.1002"],
            (
                "@article{c, author = {Doe, Jane}, title = {A paper with a comma DOI}, journal = {J}, year = 1997,"
                f" doi = {{{comma}}}}}\n"
            ),
        ),
    }
    routes, refuse, bib = setups[case]
    _refusing(web, monkeypatch, routes, refuse)
    s = _audit_text(tmp_path, bib)
    assert s["status"] == {"unchecked": 1}, (case, s["status"])


def test_a_challenge_page_where_xml_was_asked_is_no_answer_and_never_cached(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, [], ["export.arxiv.org/api/query?id_list"], html=True)
    s = _audit_text(tmp_path, _ARXIV_BIB % "1706.03762v5")
    assert s["status"] == {"unchecked": 1}, s["status"]
    url_cached = list((bibaudit.Net().cache_dir / "http").glob("*.json"))
    assert not any("id_list" in p.read_text() or "Checking your browser" in p.read_text() for p in url_cached)


@pytest.mark.parametrize(
    "expect, body, blocked",
    [
        ("html", "<html><head><title>Just a moment...</title></head><body>cf-chl</body></html>", True),
        ("html", "<html><head><title>JMLR Volume 23</title></head><body>papers</body></html>", False),
        ("bibtex", "<!DOCTYPE html><html>denied</html>", True),
        ("bibtex", "@inproceedings{a, title={x}}", False),
        ("xml", "<!doctype html><html></html>", True),
        ("xml", "<?xml version='1.0'?><feed></feed>", False),
    ],
)
def test_challenge_pages_are_told_from_content(expect, body, blocked):
    assert bibaudit._challenge(body, False, expect) is blocked


def test_an_offline_run_never_caches_an_outcome_that_needed_the_network(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "http-cache"))
    s = _audit_text(tmp_path, "@book{b, author = {Doe, Jane}, title = {A Book}, publisher = {P}, year = 1990}\n", offline=True)
    assert s["status"] == {"unchecked": 1}, s["status"]
    assert not [c for c in _cache_entries(s) if c.get("status") != "unchecked"]


# ── round 5: real failures reach resolver_errors; settled records survive failures ──


def test_every_source_failure_reaches_resolver_errors_through_the_real_helpers(monkeypatch):
    """No stubbed helper: every request fails at the network, and every source
    that was asked must say so."""
    import urllib.error

    def unreachable(req, timeout=None):
        raise urllib.error.URLError("network unreachable")

    monkeypatch.setattr(litrev.urllib.request, "urlopen", unreachable)
    monkeypatch.setattr(litrev, "time", __import__("types").SimpleNamespace(sleep=lambda s: None))  # the retry backoff
    monkeypatch.setenv("S2_API_KEY", "k")
    r = litrev.resolve_published(_HE)
    sources = {x.split(":", 1)[0] for x in r.get("resolver_errors", [])}
    assert sources == {"openalex", "arxiv", "crossref", "semanticscholar"}, r.get("resolver_errors")
    assert "resolved_from" not in r


def test_a_candidate_check_that_fails_at_the_network_is_reported(monkeypatch):
    """OpenAlex (recorded) offers the CVPR DOI; checking it at Crossref fails at
    the network, through the real `litrev_get`."""
    import copy
    import urllib.error

    monkeypatch.setattr(litrev, "litrev_openalex_get", lambda url, timeout=15, strict=False: copy.deepcopy(_RESOLVE.get(url)))

    def unreachable(req, timeout=None):
        raise urllib.error.URLError("reset")

    monkeypatch.setattr(litrev.urllib.request, "urlopen", unreachable)
    monkeypatch.setattr(litrev, "time", __import__("types").SimpleNamespace(sleep=lambda s: None))  # the retry backoff
    monkeypatch.delenv("S2_API_KEY", raising=False)
    r = litrev.resolve_published(_HE)
    assert any(x.startswith("openalex: checking 10.1109/cvpr.2016.90:") and "api.crossref.org" in x
               for x in r.get("resolver_errors", [])), r.get("resolver_errors")



def _hwang_doi_only_routes():
    """Hwang reachable by its DOI only: Crossref's search finds nothing."""
    return [
        ("doi.org/doiRA/10.1126/science.1094515", _RA["doiRA"]["10.1126/science.1094515"]),
        ("api.crossref.org/journals/0036-8075/works", {"message": {"items": [{"container-title": ["Science"]}]}}),
        ("api.crossref.org/works?filter=doi:10.1126/science.1094515", {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]


def test_a_failed_relookup_never_destroys_a_settled_record(web, tmp_path, monkeypatch):
    first, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB)
    (settled,) = _cache_entries(first)
    _refusing(web, monkeypatch, [], ["api.datacite.org", "sparql.dblp.org"])
    _clear_http_cache()
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
    (kept,) = _cache_entries(second)
    # the run keeps and reports the settled record, and notes the failure
    assert second["status"] == {"cached": 1} and second["levels"] == {"final": 1}, second["status"]
    notes = [x for n in second["notices"] for x in n["notices"]]
    assert any(x.startswith("not re-verified this run (") for x in notes), notes
    assert kept == settled, "an incomplete lookup changed the settled record"
    third, _notes, _urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    assert third["status"] == {"cached": 1}, third["status"]


def test_a_recheck_of_an_audited_bib_uses_the_dois_the_cache_kept(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    assert "10.1126" not in (tmp_path / "refs.bib").read_text(), "the audit strips DOIs from the .bib"
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
    assert not second["queue"] and set(second["status"]) <= {"verified", "corrected"}, (first["status"], second["status"])


def test_an_entry_whose_names_failed_keeps_its_doi_for_a_recheck(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.openalex.org"])
    first = _audit_text(tmp_path, _HWANG_BIB)
    web(_hwang_doi_only_routes())
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
    assert not second["queue"] and set(second["status"]) <= {"verified", "corrected"}, (first["status"], second["status"])


def test_a_failed_semantic_scholar_batch_costs_a_doi_entry_only_its_names(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.semanticscholar.org"], code=400)
    monkeypatch.setenv("S2_API_KEY", "k")
    first = _audit_text(tmp_path, _HWANG_BIB)
    assert set(first["status"]) <= {"verified", "corrected"}, first["status"]
    assert any("author names not checked" in x for n in first["notices"] for x in n["notices"])
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert second["status"] == {"cached": 1}, second["status"]


def test_offline_an_arxiv_entry_without_semantic_scholars_answer_is_incomplete(web, tmp_path, monkeypatch):
    """With a key, Semantic Scholar's answer is part of an arXiv entry's verdict
    (it names the published version): offline, an answer the HTTP cache does not
    hold is no answer, as for any source."""
    web([])
    monkeypatch.setenv("S2_API_KEY", "k")
    asked = []
    real = bibaudit.s2_batch
    monkeypatch.setattr(bibaudit, "s2_batch", lambda *a, **k: asked.append(a[1]) or real(*a, **k))
    s = _audit_text(tmp_path, _ARXIV_BIB % "1706.03762", offline=True)
    assert asked == [["ARXIV:1706.03762"]], "the batch was not read from the HTTP cache offline"
    assert s["status"] == {"unchecked": 1}, s["status"]
    # (its own arXiv record not cached either: the lookup stops there, an unread claim)
    assert any("offline: not in the HTTP cache" in x for n in s["notices"] for x in n["notices"]), s["notices"]


def test_an_offline_failure_does_not_count_towards_the_two_runs_rule(web, tmp_path, monkeypatch):
    book = "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
    offline = _audit_text(tmp_path, book, offline=True)
    _refusing(web, monkeypatch, [], ["http"])
    online = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert offline["status"] == {"unchecked": 1} and online["status"] == {"unchecked": 1}, online["status"]


def test_every_host_that_failed_an_entry_is_named(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, [("api.crossref.org/works?rows", {"message": {"items": []}})], ["doi.org/doiRA", "works?filter"])
    s = _audit_text(tmp_path, _HWANG_BIB)
    note = next(x for n in s["notices"] for x in n["notices"] if "failed or refused" in x)
    assert "doi.org" in note and "api.crossref.org" in note, note


def test_a_cached_challenge_page_is_evicted_not_trusted(tmp_path, monkeypatch):
    import io
    import json
    import time

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    net = bibaudit.Net()
    url = "https://export.arxiv.org/api/query?id_list=1706.03762v5&max_results=1"
    path = net._cache_path(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"t": time.time(), "url": url, "body": "<html><title>Just a moment...</title></html>"}))
    feed = "<?xml version='1.0'?><feed><entry></entry></feed>"

    class _Body(io.BytesIO):
        headers = __import__("email.message").message.Message()

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", lambda req, timeout=None: _Body(feed.encode()))
    monkeypatch.setattr(bibaudit, "_GAP", _NoGap())
    assert net.get(url, ttl=float("inf"), expect="xml") == feed
    assert json.loads(path.read_text())["body"] == feed


@pytest.mark.parametrize(
    "expect, body, blocked",
    [
        ("html", "<html><head><title>ANUBIS: a paper about anubis</title></head><body>x</body></html>", False),
        ("html", "<html><head><title>JMLR</title><script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script></head></html>", False),
        ("html", "Rate exceeded.", True),
        ("xml", "", True),
        ("xml", "Rate exceeded.", True),
        ("xml", "<?xml version='1.0'?><html><title>Just a moment...</title></html>", True),
        ("bibtex", "", True),
        ("bibtex", "% PMLR\n@inproceedings{a}", False),
    ],
)
def test_challenge_and_empty_answers_are_told_from_content(expect, body, blocked):
    assert bibaudit._challenge(body, False, expect) is blocked


def test_an_unchecked_entry_keeps_its_doi_for_the_next_run(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    first = _audit_text(tmp_path, _HWANG_BIB)
    web(_hwang_doi_only_routes())
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert first["status"] == {"unchecked": 1}
    assert not second["queue"] and set(second["status"]) <= {"verified", "corrected"}, second["status"]


def test_a_settled_entry_failing_two_rechecks_in_a_row_stays_settled(web, tmp_path, monkeypatch):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    _clear_http_cache()  # run 1's answers would otherwise be read from the disk cache
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
    _clear_http_cache()
    third = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
    assert second["status"] == third["status"] == {"cached": 1} and not third["queue"], (second["status"], third["status"])
    assert [(c["level"], c["incomplete_runs"], bool(c["pending"])) for c in _seen(third)] == [("final", 0, True)]


# ── round 6: every unsettled entry keeps its identifiers; feeds, retries, strict 404 ──


_OPENREVIEW_URL = "https://openreview.net/forum?id=AbC123"
_HWANG_OPENREVIEW_BIB = _HWANG_BIB.replace("doi = {", f"url = {{{_OPENREVIEW_URL}}}, doi = {{")


def test_an_entry_left_unchecked_offline_keeps_its_identifiers_for_the_next_run(web, tmp_path):
    web([])
    first = _audit_text(tmp_path, _HWANG_OPENREVIEW_BIB, offline=True)
    assert first["status"] == {"unchecked": 1} and not _cache_entries(first)
    (c,) = _seen(first)
    assert c["ids"] == {"doi": "10.1126/science.1094515", "openreview": ["AbC123"]}, c
    web(_hwang_doi_only_routes())
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not second["queue"] and set(second["status"]) <= {"verified", "corrected"}, second["status"]


def test_an_entry_left_unchecked_by_an_internal_error_keeps_its_doi(web, tmp_path, monkeypatch):
    web(_hwang_doi_only_routes())

    def broken(*a, **k):
        raise KeyError("boom")

    with monkeypatch.context() as m:
        m.setattr(bibaudit, "lookup_entry", broken)
        first = _audit_text(tmp_path, _HWANG_BIB)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert first["status"] == {"unchecked": 1} and first["errors"], first
    assert not second["queue"] and set(second["status"]) <= {"verified", "corrected"}, second["status"]


def test_a_queued_entry_keeps_its_doi_for_the_next_run(web, tmp_path):
    routes = [*((f"doi.org/doiRA/{d}", b) for d, b in _RA["doiRA"].items()), ("api.crossref.org/works?", {"message": {"items": []}})]
    web(routes)
    bib = "@article{j, author = {Tanaka, Taro}, title = {A Study Nobody Indexed}, journal = {Kiyo}, year = 1950, doi = {10.11501/3050478}}\n"
    first = _audit_text(tmp_path, bib)
    assert first["status"] == {"queued": 1}, first["status"]
    _clear_http_cache()
    w = web(routes)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert any("doiRA/10.11501/3050478" in u for u in w.urls), "the second run no longer knew the entry's DOI"
    assert [c["ids"].get("doi") for c in _seen(second)] == ["10.11501/3050478"]


def test_the_cache_keeps_proceedings_identifiers_of_a_settled_entry(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_OPENREVIEW_BIB)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
    for s in (first, second):
        (c,) = _seen(s)
        assert set(s["status"]) <= {"verified", "corrected"} and c["ids"].get("openreview") == ["AbC123"], (s["status"], c)


def test_a_rules_change_keeps_the_identifiers_but_not_the_verdicts(web, tmp_path):
    import json
    from pathlib import Path

    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    path = Path(first["state"]) / "cache.json"
    cache = json.loads(path.read_text())
    cache["rules"] = "0.0.0-older"
    path.write_text(json.dumps(cache))
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert "cached" not in second["status"] and not second["queue"], second["status"]
    assert set(second["status"]) <= {"verified", "corrected"}, second["status"]


def test_an_outdated_cache_keeps_its_store_and_no_verdict():
    store = {"k": {"hash": "a", "ids": {"doi": "10.1/x", "pmlr": ["123"]}, "incomplete_runs": 1, "x-other": 1}}
    old = {"rules": "0.0.0-older", "entries": {"a": {"status": "verified", "record": "x"}}, "store": store}
    assert bibaudit.usable_cache(old) == {"version": 1, "rules": bibaudit.RULES_VERSION, "entries": {}, "store": store}


_ATOM = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">\n'
    '<title type="html">ArXiv Query: id_list=2301.04567v2</title>\n'
    "<entry><id>http://arxiv.org/abs/2301.04567v2</id><updated>2023-02-01T00:00:00Z</updated>"
    "<published>2023-01-11T00:00:00Z</published><title>%s</title>"
    "<author><name>Alexander Marder</name></author></entry></feed>"
)
_CHALLENGE_LIKE_TITLES = [
    "Access Denied: Assessing Physical Risks to Internet Access Networks",
    "Are You a Robot? Detecting Automated Respondents",
    "Just a Moment: Latency in Human Decisions",
    "Is Attention Required for In-Context Learning?",
]


@pytest.mark.parametrize("title", _CHALLENGE_LIKE_TITLES)
def test_an_atom_feed_is_an_answer_whatever_its_titles_say(title):
    assert bibaudit._challenge(_ATOM % title, False, "xml") is False


@pytest.mark.parametrize("title", [_CHALLENGE_LIKE_TITLES[0], "Network Risks to Internet Access"])
def test_an_arxiv_paper_titled_like_a_challenge_page_settles(web, tmp_path, monkeypatch, title):
    import email.message
    import io

    w = web([])

    def urlopen(req, timeout=None):
        if "export.arxiv.org/api/query" in req.full_url:

            class _Feed(io.BytesIO):
                headers = email.message.Message()

            return _Feed((_ATOM % title).encode())
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", urlopen)
    bib = f"@misc{{m, author = {{Marder, Alexander}}, title = {{{title}}}, year = 2023, eprint = {{2301.04567v2}}, archiveprefix = {{arXiv}}}}\n"
    s = _audit_text(tmp_path, bib)
    assert s["status"] == {"preprint": 1}, (title, s["status"])


@pytest.mark.parametrize(
    "body, blocked",
    [("Rate exceeded.", True), ("", True), ("  \n", True), ('{"message": {}}', False), ("[]", False)],
)
def test_a_json_answer_must_be_an_object_or_an_array(body, blocked):
    assert bibaudit._challenge(body, True, None) is blocked


def test_a_plain_text_answer_where_json_was_asked_is_never_cached(tmp_path, monkeypatch):
    import email.message
    import io

    class _Body(io.BytesIO):
        headers = email.message.Message()

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(bibaudit, "_GAP", _NoGap())
    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", lambda req, timeout=None: _Body(b"Rate exceeded."))
    net = bibaudit.Net()
    url = "https://api.crossref.org/works?filter=doi:10.1126/science.1094515"
    assert net.get_json(url, ttl=3600) is None
    assert net.failures_met() == [{"source": "api.crossref.org", "what": "search", "reason": "not JSON"}]
    assert not net._cache_path(url).exists()


@pytest.mark.parametrize("body", ["﻿@inproceedings{a, title={x}}", "﻿% PMLR\n@inproceedings{a}"])
def test_a_byte_order_mark_before_bibtex_is_not_a_challenge(body):
    assert bibaudit._challenge(body, False, "bibtex") is False


def test_an_offline_run_after_a_failure_neither_queues_the_entry_nor_counts(web, tmp_path, monkeypatch):
    book = "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
    _refusing(web, monkeypatch, [], ["http"])
    online = _audit_text(tmp_path, book)
    offline = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, offline=True)
    assert online["status"] == {"unchecked": 1} and offline["status"] == {"unchecked": 1}, offline["status"]
    notes = [x for n in offline["notices"] for x in n["notices"]]
    assert any(x.endswith("re-run to retry online") for x in notes), notes


@pytest.mark.parametrize(
    "refuse, key",
    [(["api.semanticscholar.org"], True), (["api.openalex.org"], False), (["api.crossref.org/journals"], False)],
)
def test_names_or_a_journal_authority_without_answer_settle_the_entry_at_once(web, tmp_path, monkeypatch, refuse, key):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), refuse, code=400)
    if key:
        monkeypatch.setenv("S2_API_KEY", "k")
    first = _audit_text(tmp_path, _HWANG_BIB)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    notes = [x for n in first["notices"] for x in n["notices"]]
    assert set(first["status"]) <= {"verified", "corrected"} and second["status"] == {"cached": 1}, second["status"]
    assert any(x.startswith(("author names not checked", "journal name not checked")) for x in notes), notes


def test_a_lookup_that_succeeds_clears_the_mark_of_an_earlier_failure(web, tmp_path, monkeypatch):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)

    marks = []

    def rerun(refuse):
        _refusing(web, monkeypatch, _hwang_doi_only_routes(), refuse)
        _clear_http_cache()
        s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
        marks.append({f["what"] for c in _seen(s) for f in c["pending"]})
        return s

    failed, names, again = (
        rerun(["api.crossref.org/works?filter"]),
        rerun(["api.openalex.org"]),
        rerun(["api.crossref.org/works?filter"]),
    )
    assert failed["status"] == again["status"] == {"cached": 1} and set(names["status"]) <= {"verified", "corrected"}
    assert "record" in marks[0] and "record" not in marks[1] and "record" in marks[2], marks


@pytest.mark.parametrize("helper", ["litrev_get", "litrev_openalex_get", "_http_text"])
def test_a_404_is_the_sources_answer_even_under_strict(monkeypatch, helper):
    import email.message
    import urllib.error

    def not_found(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", email.message.Message(), None)

    monkeypatch.setattr(litrev.urllib.request, "urlopen", not_found)
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    assert getattr(litrev, helper)("https://api.openalex.org/works/doi:10.1/none", strict=True) is None


def test_a_refused_request_with_a_live_openalex_key_is_reported_under_strict(monkeypatch):
    import email.message
    import io
    import urllib.error

    class _Body(io.BytesIO):
        headers = email.message.Message()

    def urlopen(req, timeout=None):
        if "openalex.org/rate-limit" in req.full_url:
            return _Body(b"{}")  # the key is live: the request itself was refused
        code = 403 if "openalex.org" in req.full_url else 404
        raise urllib.error.HTTPError(req.full_url, code, "Refused", email.message.Message(), None)

    monkeypatch.setattr(litrev.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("OPENALEX_API_KEY", "live")
    monkeypatch.delenv("S2_API_KEY", raising=False)
    url = "https://api.openalex.org/works?search=x"
    assert litrev.litrev_openalex_get(url) is None
    with pytest.raises(RuntimeError, match=r"api\.openalex\.org: HTTP 403"):
        litrev.litrev_openalex_get(url, strict=True)
    r = litrev.resolve_published(_HE)
    assert any(x.startswith("openalex:") for x in r.get("resolver_errors", [])), r.get("resolver_errors")


# ── 0.10.6 final: one completeness rule; identifiers in one store (`seen`) ──


def test_identifiers_live_in_one_store_not_in_the_settled_records(web, tmp_path):
    web(_hwang_doi_only_routes())
    s = _audit_text(tmp_path, _HWANG_BIB)
    (record,) = _cache_entries(s)
    (seen,) = _seen(s)
    assert "ids" not in record and seen["ids"] == {"doi": "10.1126/science.1094515"}, (record, seen)


def test_the_incomplete_run_count_lives_in_the_store_and_a_complete_run_resets_it(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    first = _audit_text(tmp_path, _HWANG_BIB)
    assert first["status"] == {"unchecked": 1} and [c.get("incomplete_runs") for c in _seen(first)] == [1]
    _clear_http_cache()
    web(_hwang_doi_only_routes())
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert set(second["status"]) <= {"verified", "corrected"} and not [
        c for c in _seen(second) if c.get("incomplete_runs")
    ]


def test_an_internal_error_is_not_counted_as_an_incomplete_run(web, tmp_path, monkeypatch):
    def broken(*a, **k):
        raise KeyError("boom")

    with monkeypatch.context() as m:
        m.setattr(bibaudit, "lookup_entry", broken)
        web([])
        first = _audit_text(tmp_path, _HWANG_BIB)
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    _clear_http_cache()  # run 1's not-founds are cached (a week): run 2 must meet the refusal
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert first["errors"] and second["status"] == {"unchecked": 1}, second["status"]


def test_an_entry_its_own_datacite_record_settles_is_never_searched_for(web, tmp_path, monkeypatch):
    routes = [
        *((f"doi.org/doiRA/{d}", b) for d, b in _RA["doiRA"].items()),
        *((f"api.datacite.org/dois/{d}", b) for d, b in _RA["datacite"].items()),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]
    w = web(routes)
    s = _audit_text(tmp_path, _ZENODO_BIB)
    assert s["status"] == {"verified": 1}, s["status"]
    assert not any(x in u for u in w.urls for x in ("query.bibliographic", "sparql.dblp.org", "openreview")), w.urls


def test_the_store_keeps_the_doi_a_lookup_found(web, tmp_path):
    web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))
    bib = _HWANG_BIB.replace(", doi = {10.1126/science.1094515}", "")
    assert "doi" not in bib
    s = _audit_text(tmp_path, bib)
    assert set(s["status"]) <= {"verified", "corrected"}, s["status"]
    assert [c["ids"].get("doi") for c in _seen(s)] == ["10.1126/science.1094515"]


def test_an_offline_run_between_two_incomplete_runs_keeps_the_count(web, tmp_path, monkeypatch):
    book = "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
    _refusing(web, monkeypatch, [], ["http"])
    first = _audit_text(tmp_path, book)
    offline = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, offline=True)
    third = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [s["status"] for s in (first, offline, third)] == [{"unchecked": 1}, {"unchecked": 1}, {"queued": 1}]


# ── 0.10.6 spec S2: one retry policy; failures kept apart from not-found (literature-review) ──


class _Script:
    """A fake network for literature-review: each URL fragment answers with its
    outcomes in turn (the last one repeats) — an int is that HTTP error (a
    (code, retry_after) pair adds the header), "down" a connection error,
    anything else a JSON body. Records every request and every sleep."""

    def __init__(self, monkeypatch, plan):
        import types

        self.plan, self.calls, self.sleeps = {k: list(v) for k, v in plan.items()}, [], []
        monkeypatch.setattr(litrev.urllib.request, "urlopen", self)
        monkeypatch.setattr(litrev.urllib.request, "build_opener", lambda *handlers: types.SimpleNamespace(open=self))
        monkeypatch.setattr(litrev, "time", types.SimpleNamespace(sleep=self.sleeps.append))

    def __call__(self, req, timeout=None):
        import email.message
        import io
        import json
        import urllib.error

        url = req.full_url
        self.calls.append(url)
        frag = next((f for f in self.plan if f in url), None)
        if frag is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", email.message.Message(), None)
        out = self.plan[frag][0] if len(self.plan[frag]) == 1 else self.plan[frag].pop(0)
        if out == "down":
            raise urllib.error.URLError("connection reset")
        if out == "short":
            import http.client

            class _Short(io.BytesIO):
                headers = email.message.Message()
                status = 200

                def read(self, *a):
                    raise http.client.IncompleteRead(b'{"mess')

            return _Short(b"")
        if isinstance(out, (int, tuple)):
            code, ra = out if isinstance(out, tuple) else (out, None)
            headers = email.message.Message()
            if ra is not None:
                headers["Retry-After"] = str(ra)
            raise urllib.error.HTTPError(url, code, "Error", headers, None)

        class _Body(io.BytesIO):
            headers = email.message.Message()
            status = 200

        return _Body(json.dumps(out).encode() if not isinstance(out, bytes) else out)

    def count(self, frag):
        return sum(frag in u for u in self.calls)


@pytest.mark.parametrize("first", [503, 500, 502, 429, 520, "down"])
def test_litrev_retries_a_transient_failure(monkeypatch, first):
    net = _Script(monkeypatch, {"api.crossref.org/works/10.1/x": [first, {"message": {"DOI": "10.1/x"}}]})
    assert litrev.litrev_get("https://api.crossref.org/works/10.1/x") == {"message": {"DOI": "10.1/x"}}
    assert net.count("10.1/x") == 2 and len(net.sleeps) == 1


@pytest.mark.parametrize("code", [400, 401, 403, 404, 410])
def test_litrev_does_not_retry_any_other_4xx(monkeypatch, code):
    net = _Script(monkeypatch, {"api.crossref.org/works/10.1/x": [code]})
    assert litrev.litrev_get("https://api.crossref.org/works/10.1/x") is None
    assert net.count("10.1/x") == 1 and not net.sleeps


def test_litrev_backs_off_exponentially_and_honours_retry_after_up_to_a_cap(monkeypatch):
    net = _Script(monkeypatch, {"api.crossref.org/works/10.1/x": [503, 503, (429, 7), {"message": {}}]})
    assert litrev.litrev_get("https://api.crossref.org/works/10.1/x") == {"message": {}}
    assert net.sleeps == [1.0, 2.0, 7.0], net.sleeps
    net = _Script(monkeypatch, {"api.crossref.org/works/10.1/y": [(503, 120), {"message": {}}]})
    assert litrev.litrev_get("https://api.crossref.org/works/10.1/y") == {"message": {}}
    assert net.sleeps == [120.0], net.sleeps


def test_litrev_does_not_wait_for_a_retry_after_beyond_its_cap(monkeypatch):
    net = _Script(monkeypatch, {"api.crossref.org/works/10.1/z": [(429, 121), {"message": {}}]})
    with pytest.raises(RuntimeError, match=r"api\.crossref\.org: HTTP 429"):
        litrev.litrev_get("https://api.crossref.org/works/10.1/z", strict=True)
    assert net.count("10.1/z") == 1 and not net.sleeps, net.sleeps


def test_litrev_retries_a_body_cut_short(monkeypatch):
    import http.client

    net = _Script(monkeypatch, {"api.crossref.org/works/10.1/x": ["short", {"message": {"DOI": "10.1/x"}}]})
    assert litrev.litrev_get("https://api.crossref.org/works/10.1/x") == {"message": {"DOI": "10.1/x"}}
    assert net.count("10.1/x") == 2
    del http


def test_litrev_gives_up_after_its_attempts_and_says_why(monkeypatch):
    net = _Script(monkeypatch, {"api.crossref.org/works/10.1/x": [503]})
    with pytest.raises(RuntimeError, match=r"api\.crossref\.org: HTTP 503"):
        litrev.litrev_get("https://api.crossref.org/works/10.1/x", strict=True)
    assert net.count("10.1/x") == litrev._RETRY_ATTEMPTS and net.sleeps == [1.0, 2.0, 4.0], net.sleeps


@pytest.mark.parametrize(
    "call",
    [
        lambda: litrev.litrev_openalex_get("https://api.openalex.org/works?search=x"),
        lambda: litrev._http_text("https://doi.org/10.1/x"),
        lambda: litrev.litrev_head("https://doi.org/10.1/x"),
    ],
)
def test_every_litrev_network_call_uses_the_retry_policy(monkeypatch, call):
    net = _Script(monkeypatch, {"api.openalex.org": [503, {"results": []}], "doi.org": [503, {"ok": 1}]})
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    call()
    assert len(net.calls) == 2 and net.sleeps == [1.0], net.calls


def test_semantic_scholar_uses_the_retry_policy(monkeypatch):
    net = _Script(
        monkeypatch, {"api.semanticscholar.org": [(429, 2), 503, {"externalIds": {"DOI": "10.1109/cvpr.2016.90"}}]}
    )
    monkeypatch.setenv("S2_API_KEY", "k")
    assert litrev._s2_published_doi("1512.03385") == "10.1109/cvpr.2016.90"
    assert net.sleeps == [2, 2.0], net.sleeps


def test_verify_dois_keeps_a_crossref_outage_apart_from_a_crossref_miss(monkeypatch):
    _Script(monkeypatch, {"api.crossref.org/works/10.1/down": [503], "api.crossref.org/works/10.1/miss": [404]})
    monkeypatch.setattr(litrev, "litrev_head", lambda url, timeout=10: 302)
    out = litrev.verify_dois(["10.1/down", "10.1/miss"])
    assert out["10.1/miss"]["registry"] == "non-crossref" and not out["10.1/miss"].get("failed")
    assert out["10.1/down"]["ok"] is True and out["10.1/down"]["registry"] is None, out["10.1/down"]
    assert out["10.1/down"]["failed"] == ["api.crossref.org: HTTP 503"], out["10.1/down"]


def test_verify_dois_names_the_source_when_nothing_answered(monkeypatch):
    _Script(monkeypatch, {"api.crossref.org": [404]})
    monkeypatch.setattr(litrev, "litrev_head", lambda url, timeout=10: 503)
    out = litrev.verify_dois(["10.1/x"])["10.1/x"]
    assert out["ok"] is None and out["failed"] == ["doi.org: HTTP 503"], out


def test_crossref_lookup_raises_on_a_failure_and_returns_none_for_no_match(monkeypatch):
    _Script(monkeypatch, {"query.bibliographic=fail": [503], "query.bibliographic=none": [{"message": {"items": []}}]})
    assert litrev.crossref_lookup("none") is None
    with pytest.raises(RuntimeError, match=r"api\.crossref\.org: HTTP 503"):
        litrev.crossref_lookup("fail")


def test_search_openalex_raises_on_a_failure_and_returns_nothing_for_no_hit(monkeypatch):
    _Script(monkeypatch, {"search=fail": [503], "search=none": [{"results": []}]})
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    assert litrev.search_openalex("none") == []
    with pytest.raises(RuntimeError, match=r"api\.openalex\.org: HTTP 503"):
        litrev.search_openalex("fail")


def test_expand_citations_says_which_list_could_not_be_read(monkeypatch):
    _Script(
        monkeypatch,
        {"works/doi:10.1/x": [{"id": "https://openalex.org/W1"}], "cited_by:W1": [503], "cites:W1": [{"results": []}]},
    )
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    out = litrev.expand_citations("10.1/x")
    assert out["references"] == [] and out["cited_by"] == []
    assert out["failed"] and all(f.startswith("api.openalex.org: HTTP 503") for f in out["failed"]), out


def test_expand_citations_of_an_unknown_doi_reports_no_failure(monkeypatch):
    _Script(monkeypatch, {})
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    assert litrev.expand_citations("10.1/none") == {"references": [], "cited_by": []}


def test_to_bibtex_marks_a_doi_it_could_not_fetch_and_omits_one_that_does_not_exist(monkeypatch):
    _Script(monkeypatch, {"doi.org/10.1/down": [503], "doi.org/10.1/ok": [b"@article{a, title={T}}"]})
    out = litrev.to_bibtex(["10.1/down", "10.1/ok", "10.1/none"])
    assert out["10.1/ok"].startswith("@article") and "10.1/none" not in out
    assert out["10.1/down"].startswith("@comment{") and "doi.org: HTTP 503" in out["10.1/down"], out


# ── 0.10.6 spec S1–S5 (bib-audit): answers and failures, levels, the shared store ──


def _cache_json(summary):
    import json
    from pathlib import Path

    return json.loads((Path(summary["state"]) / "cache.json").read_text())


def _write_cache(summary, data):
    import json
    from pathlib import Path

    (Path(summary["state"]) / "cache.json").write_text(json.dumps(data))


def _today():
    import datetime

    return datetime.datetime.now().astimezone().date()


def _net(tmp_path, monkeypatch, outcomes):
    """A bare Net whose requests answer `outcomes` in turn (an int: that HTTP
    error; bytes: a 200 body); returns (net, the URLs asked)."""
    import email.message
    import io
    import types
    import urllib.error

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(bibaudit, "_GAP", _NoGap())
    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=lambda s: None, time=__import__("time").time))
    asked, todo = [], list(outcomes)

    class _Body(io.BytesIO):
        headers = email.message.Message()

    def urlopen(req, timeout=None):
        asked.append(req.full_url)
        out = todo.pop(0) if len(todo) > 1 else todo[0]
        if isinstance(out, int):
            raise urllib.error.HTTPError(req.full_url, out, "Error", email.message.Message(), None)
        return _Body(out)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", urlopen)
    return bibaudit.Net(), asked


# S1 — every request ends as an answer or a technical failure, recorded with its purpose and reason


def test_a_failure_is_recorded_with_its_source_purpose_reason_and_first_date(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    s = _audit_text(tmp_path, _HWANG_BIB)
    (rec,) = _seen(s)
    failure = {"source": "api.crossref.org", "what": "record", "reason": "HTTP 403", "since": _today().isoformat()}
    assert rec["pending"] == [failure], rec
    assert any("HTTP 403" in x for n in s["notices"] for x in n["notices"]), s["notices"]


def test_a_failure_keeps_the_date_it_was_first_seen(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["pending"][0]["since"] = "2026-01-02"
    _write_cache(first, data)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [f["since"] for c in _seen(second) for f in c["pending"]] == ["2026-01-02"]


@pytest.mark.parametrize("refuse, key", [(["api.semanticscholar.org"], True), (["api.datacite.org"], False)])
def test_a_doi_entry_with_an_eprint_is_not_charged_for_arxiv_side_failures(web, tmp_path, monkeypatch, refuse, key):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), refuse, code=400)
    if key:
        monkeypatch.setenv("S2_API_KEY", "k")
    bib = _HWANG_BIB.replace("doi = {", "eprint = {2401.00001}, archiveprefix = {arXiv}, doi = {")
    s = _audit_text(tmp_path, bib)
    assert set(s["status"]) <= {"verified", "corrected"}, (s["status"], s["notices"])


@pytest.mark.parametrize("code", [404, 410])
def test_a_not_found_or_gone_record_is_an_answer(tmp_path, monkeypatch, code):
    net, asked = _net(tmp_path, monkeypatch, [code])
    assert net.get_json("https://api.crossref.org/works/10.1/x", ttl=3600) is None
    assert net.failures_met() == [] and len(asked) == 1


@pytest.mark.parametrize("code", [500, 503, 520, 599])
def test_every_5xx_is_retried(tmp_path, monkeypatch, code):
    net, asked = _net(tmp_path, monkeypatch, [code, b'{"message": {}}'])
    assert net.get_json("https://api.crossref.org/works/10.1/x", ttl=3600) == {"message": {}}
    assert len(asked) == 2 and net.failures_met() == []


# S2 — the end-of-run pass, and Crossref batches split down to the DOI they reject


def test_the_end_of_run_pass_sends_each_failed_request_once_more_after_one_pause(web, tmp_path, monkeypatch):
    import types

    sleeps = []
    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=sleeps.append, time=__import__("time").time))
    monkeypatch.setattr(bibaudit, "END_OF_RUN_PAUSE", 30.0)
    asked = []
    w = _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    real = bibaudit.urllib.request.urlopen

    def counting(req, timeout=None):
        asked.append(req.full_url)
        return real(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", counting)
    s = _audit_text(tmp_path, _HWANG_BIB)
    assert s["status"] == {"unchecked": 1}, s["status"]
    assert sum("api.crossref.org/works?filter" in u for u in asked) == 2, asked
    assert sleeps.count(30.0) == 1, sleeps
    del w


def test_a_request_refused_for_a_moment_is_settled_by_the_end_of_run_pass(web, tmp_path, monkeypatch):
    _flaky(web, monkeypatch, _hwang_doi_only_routes(), "works?filter", failures=1, code=403)
    s = _audit_text(tmp_path, _HWANG_BIB)
    assert set(s["status"]) <= {"verified", "corrected"} and s["levels"] == {"final": 1}, s


def test_a_crossref_batch_rejected_for_a_malformed_doi_is_asked_one_doi_at_a_time(web, tmp_path, monkeypatch):
    import email.message
    import urllib.error
    import urllib.parse

    bad = "10.1126/bad^doi"
    w = web(_hwang_doi_only_routes() + [(f"doi.org/doiRA/{bad}", [{"DOI": bad, "RA": "Crossref"}])])

    def rejecting(req, timeout=None):
        url = urllib.parse.unquote(req.full_url)
        if "api.crossref.org/works?filter" in url and "bad^doi" in url:
            w.urls.append(url)
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", email.message.Message(), None)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", rejecting)
    other = (
        "@article{x, author = {Roe, Rui}, title = {Another Paper Entirely}, journal = {Science}, year = 2004, doi = {"
        + bad
        + "}}\n"
    )
    s = _audit_text(tmp_path, _HWANG_BIB + other)
    # the malformed DOI is an answer (not found): neither entry is left unresolved by it
    assert sorted(c["level"] for c in _seen(s)) == ["final", "final"], (s["status"], _seen(s))
    singles = [u for u in w.urls if "filter=doi:" in u and "," not in u.split("filter=")[1].split("&")[0]]
    assert any("science.1094515" in u for u in singles) and any("bad^doi" in u for u in singles), w.urls


# S3 — a not-found is cached for a week; a technical failure never is


def test_a_not_found_is_cached_for_a_week_then_asked_again(tmp_path, monkeypatch):
    import json
    import time

    url = "https://api.crossref.org/works/10.1/none"
    net, asked = _net(tmp_path, monkeypatch, [404])
    assert net.get_json(url, ttl=bibaudit._MONTH) is None
    path = net._cache_path(url)
    assert json.loads(path.read_text())["status"] == 404
    offline = bibaudit.Net(offline=True)
    assert offline.get_json(url, ttl=bibaudit._MONTH) is None and offline.failures_met() == []
    rec = json.loads(path.read_text())
    rec["t"] = time.time() - 8 * 86400
    path.write_text(json.dumps(rec))
    bibaudit.Net().get_json(url, ttl=bibaudit._MONTH)
    assert len(asked) == 2


def test_a_search_with_no_match_is_cached_for_a_week_an_answer_for_its_ttl(tmp_path, monkeypatch):
    import json
    import time

    empty = "https://api.crossref.org/works?query.bibliographic=nothing"
    full = "https://api.crossref.org/works?query.bibliographic=something"
    other = "https://api.crossref.org/works?query.bibliographic=someone-else"
    hit = b'{"message": {"items": [{"DOI": "10.1/x"}]}}'
    net, asked = _net(tmp_path, monkeypatch, [b'{"message": {"items": []}}', hit, hit])
    net.get_json(empty, ttl=bibaudit._MONTH)
    net.get_json(full, ttl=bibaudit._MONTH)
    net.get_json(other, ttl=bibaudit._MONTH)
    net.no_match([other])  # the lookup found none of its results to be the entry: a no-match
    for url in (empty, full, other):
        path = net._cache_path(url)
        rec = json.loads(path.read_text())
        rec["t"] = time.time() - 8 * 86400
        path.write_text(json.dumps(rec))
    again = bibaudit.Net()
    for url in (empty, full, other):
        again.get_json(url, ttl=bibaudit._MONTH)
    assert asked == [empty, full, other, empty, other], asked


def test_a_technical_failure_is_never_cached(tmp_path, monkeypatch):
    url = "https://api.crossref.org/works/10.1/x"
    net, _asked = _net(tmp_path, monkeypatch, [503])
    assert net.get_json(url, ttl=3600) is None
    assert net.failures_met() == [{"source": "api.crossref.org", "what": "search", "reason": "HTTP 503"}]
    assert not net._cache_path(url).exists()


def test_an_offline_recheck_settles_an_entry_whose_lookups_met_only_answers(web, tmp_path):
    web([("api.crossref.org/works?", {"message": {"items": []}})])
    book = "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
    first = _audit_text(tmp_path, book)
    web([])
    offline = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, offline=True, recheck=True)
    assert "unchecked" not in first["status"] and offline["status"] == first["status"], (
        first["status"],
        offline["status"],
    )


# S4 — levels: correct metadata first, then retraction status


@pytest.mark.parametrize("case", ["doi-less", "datacite", "arxiv-only"])
def test_entries_without_a_crossref_doi_reach_final(web, tmp_path, case):
    if case == "doi-less":
        web([("api.crossref.org/works?", {"message": {"items": []}})])
        s = _audit_text(
            tmp_path, "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
        )
    elif case == "datacite":
        s, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB)
    else:
        web([("doi:(10.48550/arxiv.1706.03762", {"data": [_ARXIV_ATTENTION]})])
        s = _audit_text(tmp_path, _ARXIV_BIB % "1706.03762")
    assert s["levels"] == {"final": 1}, (case, s["status"], s["levels"])


def test_an_entry_whose_retraction_status_failed_is_cached_at_level_metadata(web, tmp_path, monkeypatch):
    web(_hwang_doi_only_routes())
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB)
    bibaudit.resolve(bib, "h", accept=True, note="checked by hand")
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    notes = [x for n in first["notices"] for x in n["notices"]]
    assert first["status"] == {"resolved": 1} and first["levels"] == {"metadata": 1}, first
    assert "retraction status not checked (api.crossref.org: HTTP 403); checked again next run" in notes, notes
    assert [c.get("level") for c in _cache_entries(first)] == ["metadata"]
    w = web(_hwang_doi_only_routes())
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert second["levels"] == {"final": 1} and [c.get("level") for c in _cache_entries(second)] == ["final"]
    assert [u for u in w.urls if "doiRA" not in u] == [
        "https://api.crossref.org/works?filter=doi:10.1126/science.1094515&rows=40"
    ], w.urls


def test_a_run_that_serves_the_entry_from_the_cache_neither_counts_nor_resets(web, tmp_path, monkeypatch):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["incomplete_runs"] = 1  # counted by an earlier run
    _write_cache(first, data)
    web(_hwang_doi_only_routes())
    cached = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert cached["status"] == {"cached": 1} and [c["incomplete_runs"] for c in _seen(cached)] == [1], _seen(cached)


def test_the_count_resets_when_the_entry_is_resolved_by_hand(web, tmp_path, monkeypatch):
    book = "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
    _refusing(web, monkeypatch, [], ["http"])
    first = _audit_text(tmp_path, book)
    assert [c["incomplete_runs"] for c in _seen(first)] == [1]
    bibaudit.resolve(tmp_path / "refs.bib", "b", fields={"publisher": "Press"}, note="from the book")
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert second["status"] == {"resolved": 1} and all(c["incomplete_runs"] == 0 for c in _seen(second)), _seen(second)


def test_a_review_answer_keeps_applying_after_its_own_rewrite_and_a_rules_change(web, tmp_path, monkeypatch):
    book = "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
    _refusing(web, monkeypatch, [], ["http"])
    _audit_text(tmp_path, book)
    bibaudit.resolve(tmp_path / "refs.bib", "b", fields={"note": "Unpublished manuscript"}, note="from the authors")
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert second["status"] == {"resolved": 1} and "Unpublished manuscript" in (tmp_path / "refs.bib").read_text()
    data = _cache_json(second)
    data["rules"] = "0.0.0-older"  # the verdicts are rebuilt: only the answer can settle the entry again
    _write_cache(second, data)
    third = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert third["status"] == {"resolved": 1} and not third["queue"], (third["status"], third["queue"])
    assert "Unpublished manuscript" in (tmp_path / "refs.bib").read_text()


def test_a_queue_item_keeps_its_own_problem_beside_the_outage(web, tmp_path, monkeypatch):
    routes = [
        *((f"doi.org/doiRA/{d}", b) for d, b in _RA["doiRA"].items()),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]
    _refusing(web, monkeypatch, routes, ["sparql.dblp.org"])
    bib = "@article{j, author = {Tanaka, Taro}, title = {A Study Nobody Indexed}, journal = {Kiyo}, year = 1950, doi = {10.11501/3050478}}\n"
    _audit_text(tmp_path, bib)
    _clear_http_cache()
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    (item,) = second["queue"]
    assert item["problem"].startswith("no source knows this entry; ") and "sparql.dblp.org" in item["problem"], item


def test_an_offline_run_says_names_were_not_checked_and_keeps_the_level(web, tmp_path):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    web([])
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, offline=True, recheck=True)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert "author names not checked (offline)" in notes and s["levels"] == {"final": 1}, (s["levels"], notes)
    assert "journal name not checked (offline)" in notes, notes


# S5 — the store: keyed by citation key, shared, pruned after 90 days


def test_the_store_holds_one_record_per_citation_key(web, tmp_path):
    web(_hwang_doi_only_routes())
    s = _audit_text(tmp_path, _HWANG_BIB)
    store = _cache_json(s)["store"]
    assert list(store) == ["h"], store
    assert {"hash", "title", "author", "ids", "level", "pending", "incomplete_runs", "seen"} <= set(store["h"]), store[
        "h"
    ]
    assert store["h"]["author"] == "hwang", store["h"]
    assert store["h"]["seen"] == _today().isoformat() and store["h"]["level"] == "final"


def test_a_hand_edit_keeps_the_identifiers(web, tmp_path):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    bib = tmp_path / "refs.bib"
    assert "1669--1674" in bib.read_text()
    bib.write_text(bib.read_text().replace("1669--1674", "1669--1675"))  # same title, authors, year
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


@pytest.mark.parametrize(
    "edit",
    [
        (
            "Evidence of a Pluripotent Human Embryonic Stem Cell Line Derived from a Cloned Blastocyst",
            "Quantum Chromodynamics on a Lattice",
        ),
        ("Hwang, Woo Suk", "Kim, Jin"),
    ],
)
def test_a_different_title_or_first_author_under_the_same_key_recovers_nothing(web, tmp_path, edit):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    bib = tmp_path / "refs.bib"
    assert edit[0] in bib.read_text()
    bib.write_text(bib.read_text().replace(*edit))
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI could settle it
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["status"] == {"queued": 1} and [c["ids"] for c in _seen(s) if c["hash"] != "x"] == [{}], s["status"]


def test_a_recovered_doi_is_checked_like_the_entrys_own(web, tmp_path):
    import json

    s, _notes, _urls = _doi_audit(web, tmp_path, _HWANG_BIB)
    data = _cache_json(s)
    data["store"]["h"]["ids"] = {"doi": _ZENODO}
    data["store"]["h"]["written"] = []  # an identifier the user never wrote
    data["store"]["h"]["hash"] = "x"
    data["store"]["h"]["title"] = "evidence pluripotent human embryonic stem cell line derived"  # more than a hand edit away
    data["entries"] = {}
    _write_cache(s, data)
    again, notes, _urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    # recovered, and another paper: named once, dropped, and never recovered again
    assert any(x.startswith(f"DOI {_ZENODO} is another paper") for x in notes), notes
    assert _ZENODO not in json.dumps(_written(tmp_path))
    assert _ZENODO not in json.dumps(_cache_json(again)["store"]["h"].get("ids"))
    assert _cache_json(again)["store"]["h"]["rejected"] == [_ZENODO.lower()]


_SEQUEL = "10.1126/science.9999999"
_SEQUEL_TITLE = "Evidence of a Pluripotent Human Embryonic Stem Cell Line Derived from a Cloned Blastocyst, Revisited"


def _sequel_routes():
    """Hwang's byline on a later paper (2009) whose title adds one word; Crossref's search finds nothing."""
    import copy

    rec = copy.deepcopy(_CROSSREF_WORKS["10.1126/science.1094515"])
    rec.pop("updated-by", None)
    rec.update(DOI=_SEQUEL, title=[_SEQUEL_TITLE], published={"date-parts": [[2009, 1, 9]]}, issued={"date-parts": [[2009, 1, 9]]}, volume="323", issue="5911", page="100-101")
    return [
        (f"doi.org/doiRA/{_SEQUEL}", [{"DOI": _SEQUEL, "RA": "Crossref"}]),
        ("api.crossref.org/journals/0036-8075/works", {"message": {"items": [{"container-title": ["Science"]}]}}),
        (f"api.crossref.org/works?filter=doi:{_SEQUEL}", {"message": {"items": [rec]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]


def test_a_recovered_doi_left_unread_is_never_taken_for_the_users_own(web, tmp_path, monkeypatch):
    sequel = _HWANG_BIB.replace("Cloned Blastocyst}", "Cloned Blastocyst, Revisited}").replace("2004", "2009")
    sequel = sequel.replace("doi = {10.1126/science.1094515}", f"doi = {{{_SEQUEL}}}")
    web(_sequel_routes())
    first = _audit_text(tmp_path, sequel)
    assert set(first["status"]) <= {"verified", "corrected"} and [c["ids"].get("doi") for c in _seen(first)] == [_SEQUEL]
    # The key given to the 2004 paper, written without a DOI; the 2009 DOI is
    # recovered by key and title, and its record cannot be read this run.
    (tmp_path / "refs.bib").write_text(_HWANG_BIB.replace(", doi = {10.1126/science.1094515}", ""))
    _clear_http_cache()
    _refusing(web, monkeypatch, _sequel_routes(), [f"filter=doi:{_SEQUEL}"])
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert "verified" not in second["status"] and "corrected" not in second["status"], second["status"]
    _clear_http_cache()
    web(_sequel_routes())
    third = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert _written(tmp_path)["year"] == "2004" and "Revisited" not in _written(tmp_path)["title"], _written(tmp_path)
    (c,) = _seen(third)
    assert _SEQUEL not in str(c["ids"]) and c["rejected"] == [_SEQUEL], c


def _sequel_then_hwang(web, tmp_path):
    """Run 1 audits the 2009 paper (its DOI written); the key is then given to the 2004 paper, no DOI written."""
    sequel = _HWANG_BIB.replace("Cloned Blastocyst}", "Cloned Blastocyst, Revisited}").replace("2004", "2009")
    web(_sequel_routes())
    _audit_text(tmp_path, sequel.replace("doi = {10.1126/science.1094515}", f"doi = {{{_SEQUEL}}}"))
    (tmp_path / "refs.bib").write_text(_HWANG_BIB.replace(", doi = {10.1126/science.1094515}", ""))
    _clear_http_cache()


def test_an_unread_recovered_doi_keeps_its_entry_unresolved_whatever_a_search_finds(web, tmp_path, monkeypatch):
    _sequel_then_hwang(web, tmp_path)
    hwang = _CROSSREF_WORKS["10.1126/science.1094515"]
    found = [*_sequel_routes()[:3], ("query.bibliographic", {"message": {"items": [hwang]}}), *_sequel_routes()[3:]]
    _refusing(web, monkeypatch, found, [f"filter=doi:{_SEQUEL}"])
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    (c,) = _seen(s)
    assert s["status"] == {"unchecked": 1} and c.get("unverified") == [_SEQUEL], (s["status"], c)


def test_a_recovered_doi_unread_at_first_is_checked_by_the_end_of_run_pass(web, tmp_path, monkeypatch):
    _sequel_then_hwang(web, tmp_path)
    _flaky(web, monkeypatch, _sequel_routes(), f"filter=doi:{_SEQUEL}", failures=1, code=403)
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    (c,) = _seen(s)
    assert c["rejected"] == [_SEQUEL] and "unverified" not in c, c  # read at the second attempt: another paper


def test_a_key_given_to_another_work_and_back_settles_on_its_own_doi_again(web, tmp_path):
    hwang = _CROSSREF_WORKS["10.1126/science.1094515"]
    sequel_text = _HWANG_BIB.replace("Cloned Blastocyst}", "Cloned Blastocyst, Revisited}").replace("2004", "2009")
    texts = {"hwang": _HWANG_BIB.replace(", doi = {10.1126/science.1094515}", ""), "sequel": sequel_text.replace(", doi = {10.1126/science.1094515}", "")}
    sequel = _sequel_routes()[2][1]["message"]["items"][0]

    def routes(found):  # Crossref's search finds the work the key now holds
        return [
            *_sequel_routes()[:3],
            *_hwang_doi_only_routes()[:3],
            ("query.bibliographic", {"message": {"items": [found]}}),
            ("api.crossref.org/works?", {"message": {"items": []}}),
        ]

    runs = []
    for which, found in (("hwang", hwang), ("sequel", sequel), ("hwang", hwang), ("hwang", hwang)):
        _clear_http_cache()
        web(routes(found))
        runs.append(_audit_text(tmp_path, texts[which]) if not runs else bibaudit.audit(_rewrite(tmp_path, texts[which]), run_tidy=False, run_validate=False))
        (c,) = _seen(runs[-1])
        runs[-1] = (runs[-1]["status"], c["ids"].get("doi"), c["rejected"])
    assert [r[1] for r in runs] == ["10.1126/science.1094515", _SEQUEL, "10.1126/science.1094515", "10.1126/science.1094515"], runs
    assert "10.1126/science.1094515" not in runs[2][2] + runs[3][2], runs


def _rewrite(tmp_path, text):
    """The .bib with its one entry replaced by `text` (the key given to another work)."""
    bib = tmp_path / "refs.bib"
    bib.write_text(text)
    return bib


def test_fields_and_keys_another_tool_wrote_survive_a_rewrite(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["other_tool"] = {"kept": True}
    data["store"]["h"]["other_field"] = 1
    data["store"]["zz"] = {"seen": _today().isoformat(), "theirs": 2}
    _write_cache(first, data)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    after = _cache_json(second)
    assert after["other_tool"] == {"kept": True} and after["store"]["h"]["other_field"] == 1
    assert after["store"]["zz"] == {"seen": _today().isoformat(), "theirs": 2}


def test_a_store_record_whose_key_was_absent_for_90_days_is_pruned(web, tmp_path):
    import datetime

    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    for k, days in (("gone", 91), ("recent", 89)):
        data["store"][k] = {"seen": (_today() - datetime.timedelta(days=days)).isoformat(), "ids": {}}
    _write_cache(first, data)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert sorted(_cache_json(second)["store"]) == ["h", "recent"]


def test_identifiers_are_taken_over_from_a_0105_cache(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    (h,) = _cache_json(first)["entries"]
    _write_cache(
        first,
        {
            "version": 1,
            "rules": "0.10.5-3",
            "entries": {h: {"status": "verified", "ids": {"doi": "10.1126/science.1094515"}}},
        },
    )
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not second["queue"] and set(second["status"]) <= {"verified", "corrected"}, second["status"]


def test_a_rekeyed_entry_is_stored_under_its_new_key(web, tmp_path):
    web(_hwang_doi_only_routes())
    tex = tmp_path / "paper.tex"
    tex.write_text("\\cite{h}\n")
    s = _audit_text(tmp_path, _HWANG_BIB, tex=[tex])
    (key,) = [k for k in _cache_json(s)["store"]]
    assert key != "h" and key.startswith("Hwang2004"), key


def test_a_host_refused_for_the_run_gets_no_request_from_the_end_of_run_pass(web, tmp_path, monkeypatch):
    import types

    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=lambda s: None, time=__import__("time").time))
    asked = []
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"], code=503)
    real = bibaudit.urllib.request.urlopen

    def counting(req, timeout=None):
        asked.append(req.full_url)
        return real(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", counting)
    s = _audit_text(tmp_path, _HWANG_BIB)
    # three failed attempts refuse the host for the run: the pass sends it nothing more
    assert s["status"] == {"unchecked": 1} and sum("api.crossref.org/works?filter" in u for u in asked) == 3, asked


def test_a_crossref_batch_refused_with_429_is_not_split(tmp_path, monkeypatch):
    net, asked = _net(tmp_path, monkeypatch, [429])
    bibaudit.crossref_by_dois(net, ["10.1/a", "10.1/b"], failed := {})
    assert all("10.1/a,doi:10.1/b" in u for u in asked) and set(failed) == {"10.1/a", "10.1/b"}, asked


def test_a_crossref_batch_missing_a_doi_is_cached_for_a_week(tmp_path, monkeypatch):
    import json

    net, _asked = _net(tmp_path, monkeypatch, [b'{"message": {"items": [{"DOI": "10.1/a", "title": ["A"]}]}}'])
    bibaudit.crossref_by_dois(net, ["10.1/a", "10.1/b"])
    (path,) = (tmp_path / "ccsci" / "bibaudit" / "http").glob("*.json")
    assert json.loads(path.read_text()).get("brief") is True


def test_an_empty_atom_feed_is_cached_for_a_week(tmp_path, monkeypatch):
    import json

    feed = b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>q</title></feed>'
    net, _asked = _net(tmp_path, monkeypatch, [feed])
    url = "https://export.arxiv.org/api/query?search_query=ti:nothing"
    net.get(url, ttl=bibaudit._MONTH, expect="xml")
    assert json.loads(net._cache_path(url).read_text()).get("brief") is True


def test_an_entry_whose_key_was_renamed_by_hand_keeps_its_identifiers(web, tmp_path):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    bib = tmp_path / "refs.bib"
    bib.write_text(bib.read_text().replace("@article{h,", "@article{hwangCloning,"))
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False, recheck=True)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_a_doi_given_by_hand_starts_the_count_again(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    _audit_text(tmp_path, _HWANG_BIB)
    bibaudit.resolve(tmp_path / "refs.bib", "h", doi="10.1126/science.1094515", note="from the paper")
    _clear_http_cache()
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert second["status"] == {"unchecked": 1}, second["status"]


def test_a_store_record_without_an_author_is_matched_on_its_title(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    del data["store"]["h"]["author"]
    _write_cache(first, data)
    bib = tmp_path / "refs.bib"
    assert "Hwang, Woo Suk" in bib.read_text()
    bib.write_text(bib.read_text().replace("Hwang, Woo Suk", "Hwang, W. S."))
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_a_bibliography_not_audited_for_90_days_keeps_its_identifiers(web, tmp_path):
    import datetime

    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["seen"] = (_today() - datetime.timedelta(days=120)).isoformat()
    data["entries"] = {}
    _write_cache(first, data)
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]
    assert _cache_json(s)["store"]["h"]["seen"] == _today().isoformat()


def test_pruning_spares_a_key_present_in_the_run_even_when_its_entry_is_deleted(web, tmp_path):
    import datetime

    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["seen"] = (_today() - datetime.timedelta(days=120)).isoformat()
    _write_cache(first, data)
    bibaudit.resolve(tmp_path / "refs.bib", "h", delete=True, note="a duplicate")
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [d["key"] for d in s["deleted"]] == ["h"] and "h" in _cache_json(s)["store"]


@pytest.mark.parametrize("code, single", [(400, True), (422, True), (401, False), (403, False), (429, False)])
def test_a_crossref_batch_is_asked_one_doi_at_a_time_only_when_rejected_as_malformed(
    tmp_path, monkeypatch, code, single
):
    net, asked = _net(tmp_path, monkeypatch, [code])
    failed: dict = {}
    bibaudit.crossref_by_dois(net, ["10.1/a", "10.1/b"], failed)
    singles = [u for u in asked if "10.1/a,doi:10.1/b" not in u]
    assert bool(singles) is single, asked
    reasons = {net.failure(k)["reason"] for keys in failed.values() for k in keys}
    assert reasons == (set() if single else {f"HTTP {code}"}), reasons  # a malformed DOI is an answer


def test_any_complete_run_resets_the_count_also_one_that_ends_queued(web, tmp_path, monkeypatch):
    routes = [
        *((f"doi.org/doiRA/{d}", b) for d, b in _RA["doiRA"].items()),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]
    bib = "@article{j, author = {Tanaka, Taro}, title = {A Study Nobody Indexed}, journal = {Kiyo}, year = 1950, doi = {10.11501/3050478}}\n"
    _refusing(web, monkeypatch, routes, ["sparql.dblp.org"])
    first = _audit_text(tmp_path, bib)
    _clear_http_cache()
    web(routes)
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert first["status"] == {"unchecked": 1} and second["status"] == {"queued": 1}
    assert [c["incomplete_runs"] for c in _seen(second)] == [0] and second["levels"] == {"final": 1}, second["levels"]


def test_a_failed_published_version_fetch_does_not_hold_an_upgraded_entry():
    failure = {"source": "api.crossref.org", "what": "published-version", "reason": "HTTP 503"}
    res = {"status": "upgraded", "notices": [], "problem": None}
    out = bibaudit.completeness(res, [failure], 0, False)
    assert out["status"] == "upgraded" and out["level"] == "final", out
    held = bibaudit.completeness({**res, "status": "preprint"}, [failure], 0, False)
    assert held["status"] == "unchecked" and held["level"] == "unresolved", held


def test_a_metadata_entry_whose_doi_crossref_does_not_hold_becomes_final(web, tmp_path, monkeypatch):
    web(_hwang_doi_only_routes())
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB)
    bibaudit.resolve(bib, "h", accept=True, note="checked by hand")
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    web([r for r in _hwang_doi_only_routes() if "filter=doi" not in r[0]])  # the filter answers: no such DOI
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert first["levels"] == {"metadata": 1} and second["levels"] == {"final": 1}, (first["levels"], second["levels"])


def test_a_crossref_settled_entry_remembers_its_agency(web, tmp_path):
    bib, first = _first_audit(web, tmp_path)
    assert [c.get("doi_ra") for c in _cache_entries(first)] == ["crossref"]
    _age_update_checks(first, 31)
    _clear_http_cache()
    w = web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))
    bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert not any("doiRA" in u for u in w.urls) and any("works?filter=doi:" in u for u in w.urls), w.urls


def test_a_cached_entry_at_level_metadata_becomes_final_once_its_retraction_status_is_read(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    (h,) = data["entries"]
    data["entries"][h].update(level="metadata", updates_checked=None)
    _write_cache(first, data)
    w = web(_hwang_doi_only_routes())
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert second["status"] == {"cached": 1} and second["levels"] == {"final": 1}, (second["status"], second["levels"])
    assert [c["level"] for c in _cache_entries(second)] == ["final"]
    assert [u for u in w.urls if "doiRA" not in u] == [
        "https://api.crossref.org/works?filter=doi:10.1126/science.1094515&rows=40"
    ], w.urls


def test_an_agency_learned_by_a_recheck_is_not_asked_again(web, tmp_path):
    bib, first = _first_audit(web, tmp_path)
    data = _cache_json(first)
    for rec in data["entries"].values():
        rec["doi_ra"] = None
    _write_cache(first, data)
    _age_update_checks(first, 31)
    _clear_http_cache()
    learned = web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    _age_update_checks(second, 31)
    _clear_http_cache()
    again = web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))
    bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert any("doiRA" in u for u in learned.urls) and not any("doiRA" in u for u in again.urls), again.urls


def _net_script(tmp_path, monkeypatch, outcomes):
    """Like `_net`, with headers: an outcome (code, retry_after) is that error
    with a Retry-After; "short" a 200 whose body is cut short. Returns (net,
    asked, sleeps)."""
    import email.message
    import http.client
    import io
    import types
    import urllib.error

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(bibaudit, "_GAP", _NoGap())
    sleeps = []
    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=sleeps.append, time=__import__("time").time))
    asked, todo = [], list(outcomes)

    class _Body(io.BytesIO):
        headers = email.message.Message()

    class _Short(_Body):
        def read(self, *a):
            raise http.client.IncompleteRead(b'{"mess')

    def urlopen(req, timeout=None):
        asked.append(req.full_url)
        out = todo.pop(0) if len(todo) > 1 else todo[0]
        if out == "short":
            return _Short(b"")
        if isinstance(out, tuple):
            headers = email.message.Message()
            headers["Retry-After"] = str(out[1])
            raise urllib.error.HTTPError(req.full_url, out[0], "Error", headers, None)
        return _Body(out)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", urlopen)
    return bibaudit.Net(), asked, sleeps


def test_bib_audit_does_not_wait_for_a_retry_after_beyond_120_s(tmp_path, monkeypatch):
    net, asked, sleeps = _net_script(tmp_path, monkeypatch, [(503, 121), b'{"message": {}}'])
    assert net.get_json("https://api.crossref.org/works/10.1/x", ttl=3600) is None
    assert len(asked) == 1 and not any(s >= 120 for s in sleeps), (asked, sleeps)
    assert net.failures_met()[0]["reason"].startswith("HTTP 503"), net.failures_met()
    assert not any(t > time_now() + 60 for t in net.not_before.values()), net.not_before


def time_now():
    import time

    return time.time()


def test_bib_audit_honours_a_retry_after_up_to_120_s(tmp_path, monkeypatch):
    net, asked, sleeps = _net_script(tmp_path, monkeypatch, [(503, 120), b'{"message": {}}'])
    assert net.get_json("https://api.crossref.org/works/10.1/x", ttl=3600) == {"message": {}}
    assert len(asked) == 2 and any(120 <= s <= 121 for s in sleeps), sleeps


def test_bib_audit_retries_a_body_cut_short(tmp_path, monkeypatch):
    net, asked, _sleeps = _net_script(tmp_path, monkeypatch, ["short", b'{"message": {}}'])
    assert net.get_json("https://api.crossref.org/works/10.1/x", ttl=3600) == {"message": {}}
    assert len(asked) == 2 and net.failures_met() == []


def test_a_memoised_failure_keeps_each_readers_own_purpose(tmp_path, monkeypatch):
    net, _asked = _net(tmp_path, monkeypatch, [503])
    url = "https://api.crossref.org/works?filter=doi:10.1/x&rows=40"
    net.begin()
    net.get_json(url, ttl=3600, what="record")
    assert [f["what"] for f in net.failures_met()] == ["record"]
    net.begin()
    net.get_json(url, ttl=3600, what="published-version")
    assert [f["what"] for f in net.failures_met()] == ["published-version"]


def test_identifiers_written_as_lists_or_unknown_to_this_tool_are_read_and_kept(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["ids"] = {"doi": ["10.1126/science.1094515"], "isbn": "978-0-00-000000-2"}
    data["store"]["h"]["hash"] = "edited elsewhere"
    data["entries"] = {}
    _write_cache(first, data)
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not second["queue"] and set(second["status"]) <= {"verified", "corrected"}, second["status"]
    assert _cache_json(second)["store"]["h"]["ids"].get("isbn") == "978-0-00-000000-2"


def test_a_journal_search_with_no_match_is_cached_for_a_week(tmp_path, monkeypatch):
    import json

    net, _asked = _net(tmp_path, monkeypatch, [b'{"results": []}'])
    url = "https://api.openalex.org/sources?search=Nowhere%20Journal"
    net.get_json(url, ttl=bibaudit._MONTH)
    assert json.loads(net._cache_path(url).read_text()).get("brief") is True


# S4 — a DOI is the entry's only once its own record passed the identity check

_LECUN = {
    "DOI": "10.1038/nature14539",
    "type": "journal-article",
    "title": ["Deep learning"],
    "author": [
        {"given": "Yann", "family": "LeCun"},
        {"given": "Yoshua", "family": "Bengio"},
        {"given": "Geoffrey", "family": "Hinton"},
    ],
    "container-title": ["Nature"],
    "volume": "521",
    "issue": "7553",
    "page": "436-444",
    "published": {"date-parts": [[2015, 5, 27]]},
}
_LECUN_WITH_HWANGS_DOI = (
    "@article{l, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning},"
    " journal = {Nature}, year = 2015, doi = {10.1126/science.1094515}}\n"
)


def _lecun_routes():
    return [
        ("doi.org/doiRA/10.1126/science.1094515", _RA["doiRA"]["10.1126/science.1094515"]),
        ("doi.org/doiRA/10.1038", [{"DOI": "10.1038/nature14539", "RA": "Crossref"}]),
        (
            "api.crossref.org/works?filter=doi:10.1126/science.1094515",
            {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}},
        ),
        ("api.crossref.org/works?filter=doi:10.1038/nature14539", {"message": {"items": [_LECUN]}}),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": [_LECUN]}}),
    ]


def test_a_wrong_doi_whose_record_failed_is_named_once_read_never_reported_retracted(web, tmp_path, monkeypatch):
    _refusing(web, monkeypatch, _lecun_routes(), ["filter=doi:10.1126/science.1094515"])
    first = _audit_text(tmp_path, _LECUN_WITH_HWANGS_DOI)
    # its own DOI unread: a search hit does not settle it
    assert first["status"] == {"unchecked": 1} and first["levels"] == {"unresolved": 1}, (
        first["status"],
        first["levels"],
    )
    assert [c["ids"].get("doi") for c in _seen(first)] == ["10.1126/science.1094515"]
    web(_lecun_routes())
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    notes = [x for n in second["notices"] for x in n["notices"]]
    assert any("DOI 10.1126/science.1094515 is another paper" in x for x in notes), notes
    assert not any(x.startswith("retracted") for x in notes) and second["levels"] == {"final": 1}, (
        notes,
        second["levels"],
    )
    assert [c["ids"].get("doi") for c in _seen(second)] == ["10.1038/nature14539"]


def test_a_claimed_doi_is_never_used_for_update_marks_before_its_identity_is_checked(web, tmp_path):
    web(_lecun_routes())
    s = _audit_text(tmp_path, _LECUN_WITH_HWANGS_DOI)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert any("10.1126/science.1094515" in x and "another paper" in x for x in notes), notes
    assert not any(x.startswith("retracted") for x in notes), notes


def test_a_failure_of_the_entrys_own_arxiv_id_is_never_reported_as_not_found(web, tmp_path, monkeypatch):
    import types

    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=lambda s: None, time=__import__("time").time))
    _refusing(web, monkeypatch, [], ["api.datacite.org", "export.arxiv.org"], code=503)
    s = _audit_text(tmp_path, _ARXIV_BIB % "1706.03762")
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert s["status"] == {"unchecked": 1} and s["levels"] == {"unresolved": 1}, s["status"]
    assert not any("not found" in x for x in notes), notes


# S2 — the end-of-run pass re-sends each failed request exactly, and keeps no worse result


def _flaky(web, monkeypatch, routes, fragment, failures=1, code=503):
    """Install `routes`; the first `failures` requests whose URL holds `fragment`
    fail with `code`, later ones are answered. Returns the URLs asked."""
    import email.message
    import types
    import urllib.error

    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=lambda s: None, time=__import__("time").time))
    w = web(routes)
    left = {"n": failures}

    def urlopen(req, timeout=None):
        if fragment in req.full_url and left["n"] > 0:
            left["n"] -= 1
            w.urls.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, code, "Error", email.message.Message(), None)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", urlopen)
    return w.urls


def _count_lookups(monkeypatch):
    calls = []
    real = bibaudit.lookup_entry

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(bibaudit, "lookup_entry", counting)
    return calls


def test_the_end_of_run_pass_resends_a_failed_batch_as_the_same_batch(web, tmp_path, monkeypatch):
    import urllib.parse

    other = "10.1126/other.0000001"
    w = web(_hwang_doi_only_routes())
    seen = {"n": 0}

    def refused_once(req, timeout=None):
        url = urllib.parse.unquote(req.full_url)
        if "filter=doi:10.1126/science.1094515,doi:10.1126/other.0000001" in url:
            seen["n"] += 1
            if seen["n"] == 1:
                raise _http_error(req, 403)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", refused_once)
    second = (
        "@article{x, author = {Roe, Rui}, title = {Another Paper Entirely}, journal = {Science}, year = 2004, doi = {"
        + other
        + "}}\n"
    )
    s = _audit_text(tmp_path, _HWANG_BIB + second)
    singles = [
        u for u in w.urls if "api.crossref.org/works?filter=doi:10.1126/science.1094515&" in urllib.parse.unquote(u)
    ]
    assert seen["n"] == 2 and not singles, w.urls  # the batch as it was, sent once more — never split
    assert "unchecked" not in s["status"], s["status"]


def test_an_entry_is_looked_up_again_only_when_a_failed_request_now_answers(web, tmp_path, monkeypatch):
    calls = _count_lookups(monkeypatch)
    _refusing(web, monkeypatch, [], ["http"])
    still = _audit_text(
        tmp_path, "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
    )
    assert still["status"] == {"unchecked": 1} and len(calls) == 1, calls  # nothing answered: no second lookup
    calls.clear()
    _flaky(web, monkeypatch, _hwang_doi_only_routes(), "api.crossref.org/works?filter", failures=1, code=403)
    answered = _audit_text(tmp_path, _HWANG_BIB)
    assert set(answered["status"]) <= {"verified", "corrected"} and len(calls) == 2, (answered["status"], calls)


def test_the_end_of_run_pass_keeps_the_first_result_when_the_new_one_is_worse(web, tmp_path, monkeypatch):
    web([("api.crossref.org/works?", {"message": {"items": []}})])
    real = bibaudit.lookup_entry
    calls = []

    def lookup(net, *a, **k):
        calls.append(1)
        if len(calls) == 1:
            net.get_json("https://flaky.example.org/x")  # fails now, answers in the end-of-run pass
        else:
            net.get_json("https://down1.example.org/a")  # two sources fail now: a worse result
            net.get_json("https://down2.example.org/b")
        return real(net, *a, **k)

    import email.message
    import types
    import urllib.error

    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=lambda s: None, time=__import__("time").time))
    routed = bibaudit.urllib.request.urlopen
    seen = {"flaky": 0}

    def urlopen(req, timeout=None):
        if (
            ".example.org/" in req.full_url
            and "flaky" not in req.full_url
            or ("flaky.example.org" in req.full_url and seen["flaky"] == 0)
        ):
            seen["flaky"] += "flaky" in req.full_url
            raise urllib.error.HTTPError(req.full_url, 403, "Refused", email.message.Message(), None)
        if "flaky.example.org" in req.full_url:
            return _json_body({})
        return routed(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(bibaudit, "lookup_entry", lookup)
    s = _audit_text(
        tmp_path, "@book{b, author = {Doe, Jane}, title = {A Book No Index Holds}, publisher = {P}, year = 1990}\n"
    )
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert len(calls) == 2 and any("flaky.example.org" in x for x in notes), notes
    assert not any("down1.example.org" in x for x in notes), notes


def _json_body(obj):
    import email.message
    import io
    import json

    class _Body(io.BytesIO):
        headers = email.message.Message()

    return _Body(json.dumps(obj).encode())


def test_a_names_failure_answered_by_the_end_of_run_pass_is_read_by_the_relookup(web, tmp_path, monkeypatch):
    calls = _count_lookups(monkeypatch)
    _flaky(web, monkeypatch, _hwang_doi_only_routes(), "api.openalex.org/works?filter=doi", failures=1, code=403)
    s = _audit_text(tmp_path, _HWANG_BIB)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert len(calls) == 2 and s["levels"] == {"final": 1}, (calls, s["levels"])
    assert not any(x.startswith("author names not checked") for x in notes), notes


def _lecun_dblp_routes():
    dblp = {
        "pub": {"value": "https://dblp.org/rec/journals/nature/LeCunBH15"},
        "t": {"value": "Deep learning."},
        "venue": {"value": "Nature"},
        "year": {"value": "2015"},
        "pages": {"value": "436-444"},
        "au": {"value": "1=Yann LeCun|2=Yoshua Bengio|3=Geoffrey E. Hinton"},
    }
    return [
        ("doi.org/doiRA/10.1126/science.1094515", _RA["doiRA"]["10.1126/science.1094515"]),
        (
            "api.crossref.org/works?filter=doi:10.1126/science.1094515",
            {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}},
        ),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
        ("sparql.dblp.org", {"results": {"bindings": [dblp]}}),
    ]


def test_a_record_read_by_a_wrong_doi_never_replaces_another_sources_record(web, tmp_path):
    web(_lecun_dblp_routes())
    s = _audit_text(tmp_path, _LECUN_WITH_HWANGS_DOI)
    notes = [x for n in s["notices"] for x in n["notices"]]
    named = [x for x in notes if "10.1126/science.1094515" in x]
    assert len(named) == 1 and named[0].startswith("DOI 10.1126/science.1094515 is another paper: “Evidence"), notes
    # named once, by the lookup: the dropped DOI is no retraction candidate
    assert not any(x.startswith(("retracted", "expression of concern")) for x in notes), notes
    assert not any("10.1126/science.1094515" in str(c["ids"]) for c in _seen(s)), _seen(s)
    assert set(s["status"]) <= {"verified", "corrected"}, s["status"]
    assert "10.1126/science.1094515" not in (tmp_path / "refs.bib").read_text()


def test_an_update_mark_read_that_failed_is_answered_by_the_end_of_run_pass_alone(web, tmp_path, monkeypatch):
    import email.message
    import types
    import urllib.error

    bib, first = _first_audit(web, tmp_path)
    _age_update_checks(first, 31)
    _clear_http_cache()
    calls = _count_lookups(monkeypatch)
    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=lambda s: None, time=__import__("time").time))
    w = web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))
    state = {"end": False}

    sent = []

    def urlopen(req, timeout=None):
        if "api.crossref.org/works?filter" in req.full_url:
            sent.append(req.full_url)
            if not state["end"]:
                raise urllib.error.HTTPError(req.full_url, 403, "Refused", email.message.Message(), None)
        return w(req, timeout)

    real = bibaudit.Net.resend

    def resend(self):
        state["end"] = True
        return real(self)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(bibaudit.Net, "resend", resend)
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert not calls and s["update_recheck"]["checked"] == 1, (calls, s["update_recheck"])  # no lookup: the read alone
    assert len(sent) == 2, sent  # refused, then sent once more by the pass: the re-check reads that answer
    assert any(x.startswith("retracted") for x in notes), notes
    assert [c.get("pending") for c in _seen(s)] == [[]], _seen(s)


def test_a_request_sent_again_by_the_end_of_run_pass_is_not_sent_a_third_time(web, tmp_path, monkeypatch):
    urls = _flaky(web, monkeypatch, _hwang_doi_only_routes(), "api.crossref.org/works?filter", failures=1, code=403)
    s = _audit_text(tmp_path, _HWANG_BIB)
    asked = [u for u in urls if "api.crossref.org/works?filter" in u]
    assert set(s["status"]) <= {"verified", "corrected"} and s["levels"] == {"final": 1}, (s["status"], s["levels"])
    assert len(asked) == 2, asked  # refused, then one answer the re-lookup reads


def test_a_search_answered_by_the_end_of_run_pass_is_read_again_not_its_failed_result(web, tmp_path, monkeypatch):
    calls = _count_lookups(monkeypatch)
    _flaky(web, monkeypatch, _hwang_routes(_hwang_unretracted()), "query.bibliographic", failures=1, code=403)
    no_doi = _HWANG_BIB.replace(", doi = {10.1126/science.1094515}", "")
    assert "doi" not in no_doi
    s = _audit_text(tmp_path, no_doi)
    assert len(calls) == 2 and set(s["status"]) <= {"verified", "corrected"}, (calls, s["status"])
    assert s["levels"] == {"final": 1} and not s["queue"], s


def test_a_journal_failure_answered_by_the_end_of_run_pass_is_read_by_the_relookup(web, tmp_path, monkeypatch):
    calls = _count_lookups(monkeypatch)
    _flaky(web, monkeypatch, _hwang_doi_only_routes(), "api.crossref.org/journals", failures=1, code=403)
    s = _audit_text(tmp_path, _HWANG_BIB.replace("journal = {Science}", "journal = {Sci.}"))
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert len(calls) == 2 and s["levels"] == {"final": 1}, (calls, s["levels"])
    assert not any(x.startswith("journal name not checked") for x in notes), notes


@pytest.mark.parametrize(
    "edit",
    [
        (
            "Evidence of a Pluripotent Human Embryonic Stem Cell Line Derived from a Cloned Blastocyst",
            "Quantum Chromodynamics on a Lattice",
        ),
        ("Hwang, Woo Suk", "Kim, Jin"),
    ],
)
def test_an_identifier_not_recovered_is_never_asked_about(web, tmp_path, edit):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    bib = tmp_path / "refs.bib"
    bib.write_text(bib.read_text().replace(*edit))
    _clear_http_cache()
    w = web(_hwang_doi_only_routes())
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert not any("10.1126/science.1094515" in u for u in w.urls), w.urls
    assert not any("10.1126/science.1094515" in x for x in notes), notes


@pytest.mark.parametrize("helper", ["litrev_get", "litrev_openalex_get", "_http_text"])
def test_a_410_is_the_sources_answer_even_under_strict(monkeypatch, helper):
    _Script(monkeypatch, {"api.openalex.org": [410]})
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    assert getattr(litrev, helper)("https://api.openalex.org/works/doi:10.1/gone", strict=True) is None


def test_verify_dois_reads_a_410_at_doi_org_as_a_doi_that_does_not_resolve(monkeypatch):
    _Script(monkeypatch, {"api.crossref.org": [404]})
    monkeypatch.setattr(litrev, "litrev_head", lambda url, timeout=10: 410)
    out = litrev.verify_dois(["10.1/gone"])["10.1/gone"]
    assert out["ok"] is False and not out.get("failed"), out


# ── review of the spec round: claims, settled records, batches, the end-of-run pass ──

_LECUN_OWN_BIB = (
    "@article{l, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning},"
    " journal = {Nature}, year = 2015, doi = {10.1038/nature14539}}\n"
)


def _nosleep(monkeypatch):
    import types

    monkeypatch.setattr(bibaudit, "time", types.SimpleNamespace(sleep=lambda s: None, time=__import__("time").time))


def _http_error(req, code, retry_after=None):
    import email.message
    import urllib.error

    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(req.full_url, code, "Error", headers, None)


def test_the_own_doi_read_on_the_second_try_settles_the_entry_with_its_marks(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    lecun = {**_LECUN, "updated-by": _CROSSREF_WORKS["10.1126/science.1094515"]["updated-by"]}
    routes = [
        ("doi.org/doiRA/10.1038", [{"DOI": "10.1038/nature14539", "RA": "Crossref"}]),
        ("api.crossref.org/works?filter=doi:10.1038/nature14539", {"message": {"items": [lecun]}}),
        *[r for r in _lecun_dblp_routes() if "1094515" not in r[0]],
    ]
    w = web(routes)
    n = {"filter": 0}

    def flaky(req, timeout=None):
        if "filter=doi:10.1038/nature14539" in req.full_url:
            n["filter"] += 1
            if n["filter"] == 1:
                raise _http_error(req, 403)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", flaky)
    s = _audit_text(tmp_path, _LECUN_OWN_BIB)
    notes = [x for k in s["notices"] for x in k["notices"]]
    assert s["levels"] == {"final": 1} and any(x.startswith("retracted") for x in notes), (s["levels"], notes)
    assert [c.get("updates_checked") for c in _cache_entries(s)] == [_today().isoformat()]


def test_an_own_doi_unread_on_both_passes_keeps_the_entry_unresolved_whatever_a_search_finds(
    web, tmp_path, monkeypatch
):
    _nosleep(monkeypatch)
    other = {**_LECUN, "DOI": "10.9999/elsewhere"}
    routes = [
        ("doi.org/doiRA/10.1038", [{"DOI": "10.1038/nature14539", "RA": "Crossref"}]),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": [other]}}),
    ]
    _refusing(web, monkeypatch, routes, ["filter=doi:10.1038/nature14539"], code=503)
    s = _audit_text(tmp_path, _LECUN_OWN_BIB)
    assert s["status"] == {"unchecked": 1} and s["levels"] == {"unresolved": 1}, s["status"]
    assert [c["ids"].get("doi") for c in _seen(s)] == ["10.1038/nature14539"]
    assert "10.9999/elsewhere" not in (tmp_path / "refs.bib").read_text()


def test_an_update_mark_batch_is_asked_one_doi_at_a_time_when_crossref_rejects_one(web, tmp_path, monkeypatch):
    import urllib.parse

    _nosleep(monkeypatch)
    bad = "10.1038/bad^doi"
    routes = [
        ("doi.org/doiRA/", [{"DOI": "10.1126/science.1094515", "RA": "Crossref"}, {"DOI": bad, "RA": "Crossref"}]),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Science"]}]}}),
        (
            "api.crossref.org/works?filter=doi:10.1126/science.1094515",
            {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}},
        ),
        ("api.crossref.org/works?", {"message": {"items": [_LECUN]}}),
    ]
    w = web(routes)

    def rejecting(req, timeout=None):
        if "api.crossref.org/works?filter" in req.full_url and "bad^doi" in urllib.parse.unquote(req.full_url):
            w.urls.append(req.full_url)
            raise _http_error(req, 400)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", rejecting)
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB + _LECUN_OWN_BIB.replace("10.1038/nature14539", bad))
    bibaudit.resolve(bib, "h", accept=True, note="by hand")
    bibaudit.resolve(bib, "l", accept=True, note="by hand")
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    notes = {n["key"]: n["notices"] for n in s["notices"]}
    by_key = {c["title"].split()[0]: c for c in _seen(s)}
    assert by_key["evidence"]["level"] == "final" and any(x.startswith("retracted") for x in notes.get("h", [])), notes
    assert by_key["deep"]["level"] == "final", by_key  # its malformed DOI: an answer, nothing to check


def test_a_doi_another_tool_wrote_as_a_list_is_written_back_as_that_list(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["ids"] = {"doi": ["10.1126/science.1094515", "10.9999/second"], "pmid": 15016920}
    data["entries"] = {}
    _write_cache(first, data)
    web(_hwang_doi_only_routes())
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert _cache_json(second)["store"]["h"]["ids"] == {
        "doi": ["10.1126/science.1094515", "10.9999/second"],
        "pmid": 15016920,
    }


def test_a_settled_record_and_its_marks_survive_a_failed_retraction_read_on_a_later_run(web, tmp_path, monkeypatch):
    web(_hwang_doi_only_routes())
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB)
    bibaudit.resolve(bib, "h", accept=True, note="checked by hand")
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert any(x.startswith("retracted") for n in first["notices"] for x in n["notices"])
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    notes = [x for n in second["notices"] for x in n["notices"]]
    (c,) = _cache_entries(second)
    assert second["levels"] == {"final": 1} and c["level"] == "final" and c["update_notices"], c
    assert any(x.startswith("retracted") for x in notes), notes
    assert any(x.startswith("not re-verified this run (api.crossref.org: HTTP 403)") for x in notes), notes


def test_a_cached_entry_whose_due_recheck_fails_stays_final_with_its_marks(web, tmp_path, monkeypatch):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    _age_update_checks(first, 31)
    _clear_http_cache()
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    notes = [x for n in second["notices"] for x in n["notices"]]
    assert second["status"] == {"cached": 1} and second["levels"] == {"final": 1}, second["levels"]
    assert [c["level"] for c in _cache_entries(second)] == ["final"]
    assert any(x.startswith("retracted") for x in notes) and any("not re-verified this run" in x for x in notes), notes


def test_a_wrong_doi_is_named_in_the_result_the_end_of_run_pass_keeps(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    monkeypatch.setattr(bibaudit, "END_OF_RUN_PAUSE", 12345.0)
    phase = {"n": 1}
    real = bibaudit.Net.resend

    def resend(self):
        phase["n"] = 2
        return real(self)

    monkeypatch.setattr(bibaudit.Net, "resend", resend)
    w = web(_lecun_routes())

    def flaky(req, timeout=None):
        if phase["n"] == 1 and "query.bibliographic" in req.full_url:
            raise _http_error(req, 403)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", flaky)
    s = _audit_text(tmp_path, _LECUN_WITH_HWANGS_DOI)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert phase["n"] == 2 and set(s["status"]) <= {"verified", "corrected"}, s["status"]
    assert any(x.startswith("DOI 10.1126/science.1094515 is another paper") for x in notes), notes


_HE_CVPR = {
    "DOI": "10.1109/cvpr.2016.90",
    "type": "proceedings-article",
    "title": ["Deep Residual Learning for Image Recognition"],
    "author": [{"given": "Kaiming", "family": "He"}, {"given": "Xiangyu", "family": "Zhang"}],
    "container-title": ["2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR)"],
    "page": "770-778",
    "published": {"date-parts": [[2016, 6]]},
}
_HE_CVPR_BIB = (
    "@inproceedings{he, author = {He, Kaiming and Zhang, Xiangyu}, title = {Deep Residual Learning for Image"
    " Recognition}, booktitle = {CVPR}, year = 2016, pages = {770--778}, doi = {10.1109/cvpr.2016.90}}\n"
)


def test_a_failed_search_for_a_journal_version_is_noted_never_charged(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    routes = [
        ("doi.org/doiRA/10.1109", [{"DOI": "10.1109/cvpr.2016.90", "RA": "Crossref"}]),
        ("api.crossref.org/works?filter=doi:10.1109/cvpr.2016.90", {"message": {"items": [_HE_CVPR]}}),
    ]
    _refusing(web, monkeypatch, routes, ["query.bibliographic"], code=503)
    s = _audit_text(tmp_path, _HE_CVPR_BIB)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert s["levels"] == {"final": 1} and set(s["status"]) <= {"verified", "corrected"}, (s["status"], s["levels"])
    assert any(x.startswith("journal version not looked for (api.crossref.org: ") for x in notes), notes


def test_a_wrong_recovered_arxiv_id_is_dropped_from_the_store(web, tmp_path):
    import json

    routes = [
        ("doi:(10.48550/arxiv.1706.03762", {"data": [_ARXIV_ATTENTION]}),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": [_LECUN]}}),
    ]
    web(routes)
    bib = "@article{l, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning}, journal = {Nature}, year = 2015}\n"
    s0 = _audit_text(tmp_path, bib)
    data = _cache_json(s0)
    data["store"]["l"]["ids"] = {"arxiv": "1706.03762"}
    data["store"]["l"]["hash"] = "edited elsewhere"
    data["entries"] = {}
    _write_cache(s0, data)
    web(routes)
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
    assert "1706.03762" not in json.dumps(_cache_json(s)["store"]["l"]["ids"]), _cache_json(s)["store"]["l"]
    assert set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_a_doi_given_on_review_whose_record_keeps_failing_returns_to_the_queue(web, tmp_path, monkeypatch):
    import json
    from pathlib import Path

    _nosleep(monkeypatch)
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    s = _audit_text(tmp_path, _HWANG_BIB.replace(", doi = {10.1126/science.1094515}", ""))
    (h,) = [q["hash"] for q in s["queue"]]
    (Path(s["state"]) / "overrides.json").write_text(json.dumps({h: {"doi": "10.1126/science.1094515", "note": "x"}}))
    out = []
    for _ in range(3):
        _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
        r = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
        out.append((r["status"], [c.get("incomplete_runs") for c in _seen(r)]))
    assert [st for st, _ in out] == [{"unchecked": 1}, {"queued": 1}, {"queued": 1}], out
    assert [n for _, n in out] == [[1], [2], [3]], out


def test_a_journal_or_names_failure_names_its_source_and_stays_open_in_the_store(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/journals", "api.openalex.org"])
    s = _audit_text(tmp_path, _HWANG_BIB.replace("journal = {Science}", "journal = {Sci.}"))
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert any(
        x.startswith("journal name not checked (api.crossref.org: HTTP 403") and x.endswith("kept as written")
        for x in notes
    ), notes
    assert {f["what"] for c in _seen(s) for f in c["pending"]} >= {"journal", "names"}, _seen(s)
    assert s["levels"] == {"final": 1}


def test_a_429_with_a_retry_after_within_the_cap_is_a_wait_not_a_strike(tmp_path, monkeypatch):
    net, asked, _sleeps = _net_script(tmp_path, monkeypatch, [(429, 1), (429, 1), (429, 1), b'{"message": {}}'])
    assert net.get_json("https://api.crossref.org/works/10.1/x", ttl=3600) == {"message": {}}
    assert len(asked) == 4 and "api.crossref.org" not in net.down, asked


def test_a_retry_after_beyond_the_cap_takes_the_host_out_and_the_end_of_run_pass_skips_it(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    passes = []
    real = bibaudit.Net.resend
    monkeypatch.setattr(bibaudit.Net, "resend", lambda self: passes.append(1) or real(self))
    w = web(_hwang_doi_only_routes())

    def busy(req, timeout=None):
        if "api.crossref.org" in req.full_url:
            w.urls.append(req.full_url)
            raise _http_error(req, 503, retry_after=3600)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", busy)
    s = _audit_text(tmp_path, _HWANG_BIB)
    asked = [u for u in w.urls if "api.crossref.org" in u]
    assert s["status"] == {"unchecked": 1} and len(asked) == 1, asked  # out at once, not asked again in the pass
    assert not passes  # nothing else failed: no end-of-run pass, and no pause


def test_a_sign_in_is_never_sent_again_by_the_end_of_run_pass(tmp_path, monkeypatch):
    net, asked = _net(tmp_path, monkeypatch, [403])
    monkeypatch.setenv("OPENREVIEW_USERNAME", "u")
    monkeypatch.setenv("OPENREVIEW_PASSWORD", "p")
    assert bibaudit.openreview_login(net) is False
    assert net.resendable() == [] and len(asked) == 1, (net.resendable(), asked)


def test_a_malformed_doi_is_a_not_found_answer_cached_like_one(tmp_path, monkeypatch):
    import json
    import time

    net, asked = _net(tmp_path, monkeypatch, [400])
    failed: dict = {}
    assert bibaudit.crossref_by_dois(net, ["10.1/bad^doi"], failed) == {} and not failed
    url = asked[0]
    rec = json.loads(net._cache_path(url).read_text())
    assert rec.get("status") == 400, rec
    again = bibaudit.Net()
    again.get_json(url, ttl=bibaudit._MONTH, gone=(400, 422))
    assert len(asked) == 1  # read from the cache
    rec["t"] = time.time() - 8 * 86400
    net._cache_path(url).write_text(json.dumps(rec))
    bibaudit.Net().get_json(url, ttl=bibaudit._MONTH, gone=(400, 422))
    assert len(asked) == 2  # a not-found expires after a week


def test_a_search_none_of_whose_results_is_the_entry_is_asked_again_within_a_week(web, tmp_path):
    import json
    from pathlib import Path

    unknown = "@article{x, author = {Roe, Rui}, title = {Another Paper Entirely}, journal = {Science}, year = 2004}\n"
    web([("api.crossref.org/works?", {"message": {"items": [_LECUN]}})])
    s = _audit_text(tmp_path, unknown)
    assert s["status"] == {"queued": 1}, s["status"]
    import os

    cache = Path(os.environ["XDG_CACHE_HOME"]) / "ccsci" / "bibaudit"
    recs = [json.loads(p.read_text()) for p in cache.rglob("*.json")]
    searches = [r for r in recs if "query.bibliographic" in r.get("url", "") and r.get("body")]
    assert searches and all(r.get("brief") for r in searches), [(r["url"], r.get("brief")) for r in searches]


_LECUN_NO_DOI_BIB = (
    "@article{l, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning},"
    " journal = {Nature}, year = 2015}\n"
)


def _lecun_dblp_carrying_hwangs_doi():
    routes = _lecun_dblp_routes()
    (dblp,) = routes[-1][1]["results"]["bindings"]
    return [
        *routes[:-1],
        (
            "sparql.dblp.org",
            {"results": {"bindings": [{**dblp, "doi": {"value": "https://doi.org/10.1126/science.1094515"}}]}},
        ),
    ]


def test_another_sources_record_carrying_a_wrong_doi_loses_it_and_merges_with_nothing(web, tmp_path):
    web(_lecun_dblp_carrying_hwangs_doi())
    s = _audit_text(tmp_path, _HWANG_BIB + _LECUN_NO_DOI_BIB)
    out = bibaudit.parse_bib((tmp_path / "refs.bib").read_text())["entries"]
    notes = {n["key"]: n["notices"] for n in s["notices"]}
    lecun = next(e for e in out if "Deep" in e["fields"]["title"])
    assert s["entries_out"] == 2 and not s["merged"] and "doi" not in lecun["fields"], (s["merged"], out)
    assert not any(x.startswith("retracted") for k, xs in notes.items() if k == "l" for x in xs), notes
    assert any(x.startswith("DOI 10.1126/science.1094515 (named by dblp) is another paper") for x in notes["l"]), notes
    assert {c["title"]: c["rejected"] for c in _seen(s)}["deep learning"] == [], _seen(s)  # not recovered: not rejected


def test_duplicates_are_matched_on_verified_identifiers_only(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    _refusing(web, monkeypatch, _lecun_dblp_carrying_hwangs_doi(), ["filter=doi:10.1126/science.1094515"])
    s = _audit_text(tmp_path, _HWANG_BIB + _LECUN_NO_DOI_BIB)
    assert s["entries_out"] == 2 and not s["merged"], s["merged"]


def test_a_wrong_doi_the_user_writes_again_is_checked_again_and_named_again(web, tmp_path, monkeypatch):
    web(_lecun_routes())
    first = _audit_text(tmp_path, _LECUN_WITH_HWANGS_DOI)
    assert [(c["rejected"], c["ids"].get("doi")) for c in _seen(first)] == [([], "10.1038/nature14539")], _seen(first)
    monkeypatch.setattr(bibaudit, "RULES_VERSION", "a later rules version")
    (tmp_path / "refs.bib").write_text(_LECUN_WITH_HWANGS_DOI)  # the wrong DOI written back by hand
    web(_lecun_routes())
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert any(x.startswith("DOI 10.1126/science.1094515 is another paper") for x in notes), notes
    assert set(s["status"]) <= {"verified", "corrected"} and [c["ids"].get("doi") for c in _seen(s)] == [
        "10.1038/nature14539"
    ]


def test_a_recovered_doi_of_a_similarly_titled_work_three_years_apart_is_rejected(web, tmp_path):
    import json

    later = _HWANG_BIB.replace("year = 2004", "year = 2007").replace("Cloned Blastocyst", "Cloned Blastocyst II")
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    (tmp_path / "refs.bib").write_text(later.replace(", doi = {10.1126/science.1094515}", ""))  # another work, same key
    web(_hwang_doi_only_routes())
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    notes = [x for n in s["notices"] + s["queue"] for x in n["notices"]]
    assert s["status"] == {"queued": 1}, s["status"]  # looked up without the 2004 DOI: nothing found
    assert any(x.startswith("DOI 10.1126/science.1094515 is another paper") for x in notes), notes
    store = _cache_json(s)["store"]["h"]
    assert "10.1126" not in json.dumps(store["ids"]) and store["rejected"] == ["10.1126/science.1094515"], store


def test_a_relookup_in_the_end_of_run_pass_sends_each_new_request_once(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    w = web(_hwang_doi_only_routes())
    n = {"filter": 0}

    def flaky(req, timeout=None):
        if "api.crossref.org/works?filter" in req.full_url:
            n["filter"] += 1
            if n["filter"] == 1:
                raise _http_error(req, 403)
        if "api.openalex.org/works?filter=doi" in req.full_url:
            w.urls.append(req.full_url)
            raise _http_error(req, 503)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", flaky)
    s = _audit_text(tmp_path, _HWANG_BIB)
    asked = [u for u in w.urls if "api.openalex.org/works?filter=doi" in u]  # name evidence: the re-lookup's own
    assert set(s["status"]) <= {"verified", "corrected"} and len(asked) == 1, asked


def test_a_store_record_another_tool_wrote_with_a_raw_title_and_author_is_matched(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"].update(
        title="Evidence of a Pluripotent Human Embryonic Stem Cell Line Derived from a Cloned Blastocyst",
        author="Hwang, Woo Suk",
        hash="written elsewhere",
    )
    data["entries"] = {}
    _write_cache(first, data)
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_a_raw_title_another_tool_wrote_is_normalised_before_it_is_compared(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"].update(title="EVIDENCE OF A PLURIPOTENT HUMAN EMBRYONIC STEM CELL LINE", hash="written elsewhere")
    data["entries"] = {}
    _write_cache(first, data)
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the recovered DOI settles it
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_an_entry_its_own_datacite_preprint_record_confirms_is_still_queued_by_an_outage(web, tmp_path, monkeypatch):
    import copy

    _nosleep(monkeypatch)
    rec = copy.deepcopy(_RA["datacite"][_ZENODO])
    rec["data"]["attributes"]["types"] = {"resourceTypeGeneral": "Preprint"}
    routes = [
        *((f"doi.org/doiRA/{d}", body) for d, body in _RA["doiRA"].items()),
        (f"api.datacite.org/dois/{_ZENODO}", rec),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]
    _refusing(web, monkeypatch, routes, ["query.bibliographic"])
    first = _audit_text(tmp_path, _ZENODO_BIB)
    _clear_http_cache()
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert (first["status"], second["status"]) == ({"unchecked": 1}, {"queued": 1}), (first["status"], second["status"])


_LECUN_ATOM = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">\n'
    "<entry><id>http://arxiv.org/abs/1501.00001v1</id><updated>2015-01-02T00:00:00Z</updated>"
    "<published>2015-01-02T00:00:00Z</published><title>Deep learning</title>"
    "<author><name>Yann LeCun</name></author><author><name>Yoshua Bengio</name></author><author><name>Geoffrey Hinton</name></author>"
    "<arxiv:doi>10.1126/science.1094515</arxiv:doi></entry></feed>"
)


def test_a_doi_an_arxiv_record_lists_is_read_identity_first_and_dropped_when_another_works(web, tmp_path):
    web([
        ("export.arxiv.org", _LECUN_ATOM),
        ("doi.org/doiRA/10.1126/science.1094515", _RA["doiRA"]["10.1126/science.1094515"]),
        (
            "api.crossref.org/works?filter=doi:10.1126/science.1094515",
            {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}},
        ),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ])
    bib = (
        "@misc{a, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning}, year = 2015,"
        " eprint = {1501.00001v1}, archiveprefix = {arXiv}}\n"
    )
    s = _audit_text(tmp_path, bib)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert any(x.startswith("DOI 10.1126/science.1094515 is another paper") for x in notes), notes
    assert not any(x.startswith("retracted") for x in notes), notes
    assert "10.1126" not in (tmp_path / "refs.bib").read_text()
    assert [(c["rejected"], c["ids"].get("doi")) for c in _seen(s)] == [([], None)], _seen(s)


def test_a_settled_entry_is_matched_to_a_fresh_one_by_their_shared_record(web, tmp_path):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    bib = tmp_path / "refs.bib"
    dup = _HWANG_BIB.replace("@article{h,", "@article{h2,").replace(
        "Cloned Blastocyst", "Cloned Blastocyst (with a typo)"
    )
    bib.write_text(bib.read_text() + dup)
    web(_hwang_doi_only_routes())
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["entries_out"] == 1 and s["merged"] == ["h ← h2"], s["merged"]


def test_a_cached_alias_never_merges_an_entry_whose_doi_another_source_named_unverified(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    bib = tmp_path / "refs.bib"
    bib.write_text(bib.read_text() + _LECUN_NO_DOI_BIB)
    _clear_http_cache()
    _refusing(web, monkeypatch, _lecun_dblp_carrying_hwangs_doi(), ["filter=doi:10.1126/science.1094515"])
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["entries_out"] == 2 and not s["merged"], s["merged"]


def test_a_recovered_doi_whose_record_title_is_similar_within_a_year_is_the_entrys(web, tmp_path):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    bib = tmp_path / "refs.bib"
    bib.write_text(bib.read_text().replace("Cloned Blastocyst", "Cloned Human Blastocyst"))  # still found by key
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert set(s["status"]) <= {"verified", "corrected"} and not s["queue"], s["status"]


def test_a_recovered_doi_whose_record_first_author_differs_is_discarded(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    del data["store"]["h"]["author"]  # matched on the title alone
    _write_cache(first, data)
    bib = tmp_path / "refs.bib"
    bib.write_text(bib.read_text().replace("Hwang, Woo Suk", "Kim, Jin"))
    web(_hwang_doi_only_routes())
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["status"] == {"queued": 1}, s["status"]


def test_a_recovered_doi_that_cannot_be_read_now_stays_in_the_store(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["hash"] = "edited elsewhere"
    data["store"]["h"]["title"] = "evidence pluripotent human embryonic stem cell line derived"  # more than a hand edit away
    data["entries"] = {}
    _write_cache(first, data)
    _clear_http_cache()
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [c["ids"].get("doi") for c in _seen(s)] == ["10.1126/science.1094515"], _seen(s)
    assert s["status"] == {"unchecked": 1} and s["levels"] == {"unresolved": 1}, s["status"]  # a claim, unread


def test_a_recovered_doi_read_by_a_later_run_is_no_longer_unverified(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))  # found by Crossref's search: not the user's
    first = _audit_text(tmp_path, _HWANG_BIB.replace(", doi = {10.1126/science.1094515}", ""))
    assert [c["ids"].get("doi") for c in _seen(first)] == ["10.1126/science.1094515"], _seen(first)
    data = _cache_json(first)
    data["store"]["h"]["hash"] = "edited elsewhere"
    data["store"]["h"]["title"] = "evidence pluripotent human embryonic stem cell line derived"  # more than a hand edit away
    data["entries"] = {}
    _write_cache(first, data)
    _clear_http_cache()
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    unread = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [c.get("unverified") for c in _seen(unread)] == [["10.1126/science.1094515"]], _seen(unread)
    _clear_http_cache()
    web(_hwang_doi_only_routes())
    read = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [(c["ids"].get("doi"), "unverified" in c) for c in _seen(read)] == [("10.1126/science.1094515", False)], _seen(read)


def test_a_names_failure_answered_by_the_end_of_run_pass_is_no_longer_open(web, tmp_path, monkeypatch):
    _flaky(web, monkeypatch, _hwang_doi_only_routes(), "api.openalex.org/works?filter=doi", failures=1, code=403)
    s = _audit_text(tmp_path, _HWANG_BIB)
    assert [c["pending"] for c in _seen(s)] == [[]], _seen(s)


def test_identifiers_taken_over_from_a_0105_cache_are_not_held_to_the_strict_check(web, tmp_path):
    typo = _HWANG_BIB.replace("Cloned Blastocyst", "Cloned Blastocist")
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, typo)
    bib = tmp_path / "refs.bib"
    bib.write_text(typo.replace(", doi = {10.1126/science.1094515}", ""))
    (h,) = [c["hash"] for c in _seen(first)]
    h = bibaudit.content_hash(bibaudit._prepare(bibaudit.parse_bib(bib.read_text())["entries"][0])[0])
    _write_cache(
        first,
        {
            "version": 1,
            "rules": "0.10.5-3",
            "entries": {h: {"status": "verified", "ids": {"doi": "10.1126/science.1094515"}}},
        },
    )
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_a_rejected_doi_in_the_store_is_never_asked_claimed_or_applied(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["rejected"] = ["10.1126/Science.1094515"]  # as the other tool writes it (any case)
    data["entries"] = {}
    _write_cache(first, data)
    _clear_http_cache()
    w = web(_hwang_doi_only_routes())
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not any("10.1126/science.1094515" in u for u in w.urls), w.urls
    assert s["status"] == {"queued": 1} and [c["ids"].get("doi") for c in _seen(s)] == [None], _seen(s)
    assert [c["rejected"] for c in _seen(s)] == [["10.1126/science.1094515"]]


def test_a_wrong_doi_another_source_names_is_named_and_never_applied_on_every_run(web, tmp_path):
    web(_lecun_dblp_carrying_hwangs_doi())
    first = _audit_text(tmp_path, _LECUN_NO_DOI_BIB)
    assert [(c["rejected"], c["ids"].get("doi")) for c in _seen(first)] == [([], None)], _seen(first)
    data = _cache_json(first)
    data["entries"] = {}
    _write_cache(first, data)
    web(_lecun_dblp_carrying_hwangs_doi())
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert any(x.startswith("DOI 10.1126/science.1094515 (named by dblp) is another paper") for x in notes), notes
    assert not any(x.startswith("retracted") for x in notes) and [c["ids"].get("doi") for c in _seen(s)] == [None]


def test_the_strict_recovery_check_skips_the_year_of_a_datacite_record(web, tmp_path):
    s, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB)
    data = _cache_json(s)
    (k,) = data["store"]
    data["store"][k]["hash"] = "edited elsewhere"
    data["store"][k]["title"] = "caco3 pinn standalone process simulator numpy inference engine calcium carbonate"  # recovered
    data["entries"] = {}
    _write_cache(s, data)
    bib = tmp_path / "refs.bib"
    assert "year" in bib.read_text()
    bib.write_text(re.sub(r"year = \{\d+\}", "year = {1990}", bib.read_text()))  # far from the concept DOI's year
    again, notes, _urls = _doi_audit(web, tmp_path, bib.read_text())
    assert [c["ids"].get("doi") for c in _seen(again)] == [_ZENODO.lower()], (_seen(again), notes)


def test_a_stale_preprint_whose_recheck_fails_keeps_its_verdict_and_its_count(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    for c in data["entries"].values():
        c.update(preprint=True, checked="2000-01-01")
    for r in data["store"].values():
        r["incomplete_runs"] = 1
    _write_cache(first, data)
    _clear_http_cache()
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert s["status"] == {"cached": 1} and [c["incomplete_runs"] for c in _seen(s)] == [1], (s["status"], _seen(s))


def test_a_settled_entry_whose_answer_on_review_keeps_failing_is_never_queued(web, tmp_path, monkeypatch):
    import json
    from pathlib import Path

    _nosleep(monkeypatch)
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    h = bibaudit.content_hash(
        bibaudit._prepare(bibaudit.parse_bib((tmp_path / "refs.bib").read_text())["entries"][0])[0]
    )
    (Path(first["state"]) / "overrides.json").write_text(
        json.dumps({h: {"doi": "10.1126/science.1094515", "note": "x"}})
    )
    web(_hwang_doi_only_routes())
    settled = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert set(settled["status"]) <= {"verified", "corrected"}, settled["status"]
    out = []
    for _ in range(2):
        _clear_http_cache()
        _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
        r = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
        out.append((r["status"], [x["incomplete_runs"] for x in _seen(r)]))
    assert out == [({"cached": 1}, [0]), ({"cached": 1}, [0])], out  # a settled entry is never queued for an outage


def test_the_update_marks_of_a_record_that_is_not_the_entrys_are_never_applied(web, tmp_path):
    web([
        ("export.arxiv.org", _LECUN_ATOM),
        ("doi.org/doiRA/10.1126/science.1094515", _RA["doiRA"]["10.1126/science.1094515"]),
        (
            "api.crossref.org/works?filter=doi:10.1126/science.1094515",
            {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}},
        ),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ])
    bib = (
        "@misc{a, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning}, year = 2015,"
        " eprint = {1501.00001v1}, archiveprefix = {arXiv}, doi = {10.1126/science.1094515}}\n"
    )
    s = _audit_text(tmp_path, bib)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert not any(x.startswith(("retracted", "expression of concern")) for x in notes), notes
    assert any(x.startswith("DOI 10.1126/science.1094515 is another paper") for x in notes), notes


def test_a_recovered_doi_whose_record_has_another_first_author_is_discarded_even_when_the_order_is_off(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    del data["store"]["h"]["author"]  # matched on the title alone
    _write_cache(first, data)
    bib = tmp_path / "refs.bib"
    text = bib.read_text()
    assert "Hwang, Woo Suk and Ryu, Young June" in text
    bib.write_text(text.replace("Hwang, Woo Suk and Ryu, Young June", "Ryu, Young June and Hwang, Woo Suk"))
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["status"] == {"queued": 1}, s["status"]


def test_a_doi_an_unverified_record_names_is_no_key_for_duplicates(web, tmp_path, monkeypatch):
    w = web([
        ("export.arxiv.org", _LECUN_ATOM),
        ("doi.org/doiRA/10.1126/science.1094515", _RA["doiRA"]["10.1126/science.1094515"]),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Science"]}]}}),
        (
            "api.crossref.org/works?filter=doi:10.1126/science.1094515",
            {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"]]}},
        ),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ])
    n = {"filter": 0}

    def second_read_refused(req, timeout=None):
        if "works?filter=doi:10.1126/science.1094515" in req.full_url:
            n["filter"] += 1
            if n["filter"] > 1:
                raise _http_error(req, 403)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", second_read_refused)
    monkeypatch.setattr(bibaudit, "END_OF_RUN_PAUSE", 0.0)
    lecun = (
        "@misc{a, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning}, year = 2015,"
        " eprint = {1501.00001v1}, archiveprefix = {arXiv}}\n"
    )
    s = _audit_text(tmp_path, _HWANG_BIB + lecun)
    assert s["entries_out"] == 2 and not s["merged"], (s["merged"], s["status"])


def test_a_recheck_that_reads_no_mark_any_more_drops_the_old_one(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    assert [bool(c["update_notices"]) for c in _cache_entries(first)] == [True]
    _clear_http_cache()
    web(
        [("api.crossref.org/works?filter=doi:10.1126/science.1094515", {"message": {"items": [_hwang_unretracted()]}})]
        + [(p, b) for p, b in _hwang_doi_only_routes() if "works?filter" not in p]
    )
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False, recheck=True)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert not any(x.startswith(("retracted", "expression of concern")) for x in notes), notes
    assert [(c["update_notices"], c["updates_checked"]) for c in _cache_entries(s)] == [([], _today().isoformat())]


def test_two_works_sharing_an_unread_eprint_are_never_merged(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    _refusing(web, monkeypatch, [], ["api.datacite.org", "export.arxiv.org"], code=503)
    a = "@misc{a, author = {Roe, Rui}, title = {One Paper}, year = 2017, eprint = {1706.03762}, archiveprefix = {arXiv}}\n"
    b = "@misc{b, author = {Doe, Jane}, title = {Another Paper Altogether}, year = 2019, eprint = {1706.03762}, archiveprefix = {arXiv}}\n"
    s = _audit_text(tmp_path, a + b)
    assert s["entries_out"] == 2 and not s["merged"], s["merged"]


_OTHER_DOI = "10.1038/nature14539"


def test_a_new_answer_on_review_replaces_the_cached_record_marks_included(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    assert any(x.startswith("retracted") for n in first["notices"] for x in n["notices"])
    bib = tmp_path / "refs.bib"
    bibaudit.resolve(bib, "h", doi=_OTHER_DOI, note="another paper")
    both = {"message": {"items": [_CROSSREF_WORKS["10.1126/science.1094515"], _LECUN]}}
    web([
        (
            "doi.org/doiRA/",
            [{"DOI": "10.1126/science.1094515", "RA": "Crossref"}, {"DOI": _OTHER_DOI, "RA": "Crossref"}],
        ),
        ("nature14539", both),
        *_hwang_doi_only_routes(),
    ])
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    notes = [x for n in s["notices"] for x in n["notices"]]
    assert not any(x.startswith(("retracted", "expression of concern")) for x in notes), notes
    now = [c for c in _cache_entries(s) if "crossref:10.1038/nature14539" in c["aliases"]]
    assert [(c["update_notices"], c["level"]) for c in now] == [([], "final")], _cache_entries(s)


def test_a_new_answer_on_review_complete_but_for_its_retraction_read_replaces_a_final_record_at_metadata(
    web, tmp_path, monkeypatch
):
    web(_hwang_doi_only_routes())
    _audit_text(tmp_path, _HWANG_BIB)
    bib = tmp_path / "refs.bib"
    bibaudit.resolve(bib, "h", accept=True, note="checked by hand")
    _clear_http_cache()
    _refusing(web, monkeypatch, _hwang_doi_only_routes(), ["api.crossref.org/works?filter"])
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert s["levels"] == {"metadata": 1} and [c["level"] for c in _cache_entries(s)] == ["metadata"], _cache_entries(s)


def test_a_doi_the_user_writes_is_checked_even_when_rejected_and_leaves_rejected_when_it_passes(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    data = _cache_json(first)
    data["store"]["h"]["rejected"] = ["10.1126/science.1094515"]
    data["entries"] = {}
    _write_cache(first, data)
    (tmp_path / "refs.bib").write_text(_HWANG_BIB)  # the user writes the DOI
    web(_hwang_doi_only_routes())
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]
    assert [(c["rejected"], c["ids"].get("doi")) for c in _seen(s)] == [([], "10.1126/science.1094515")], _seen(s)


_PREPRINT_WITH_JOURNAL_DOI = (
    "@article{l, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning: a review},"
    " journal = {arXiv preprint}, year = 2012, doi = {10.1038/nature14539}}\n"
)


def test_a_preprint_cited_with_its_later_journal_doi_under_a_similar_title_is_corrected(web, tmp_path):
    web([
        ("doi.org/doiRA/10.1038", [{"DOI": _OTHER_DOI, "RA": "Crossref"}]),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("filter=doi:10.1038", {"message": {"items": [{**_LECUN, "issued": {"date-parts": [[2015, 5, 27]]}}]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ])
    assert bibaudit.title_match("Deep learning: a review", "Deep learning") == "soft"
    s = _audit_text(tmp_path, _PREPRINT_WITH_JOURNAL_DOI)
    assert set(s["status"]) <= {"verified", "corrected"} and s["levels"] == {"final": 1}, s["status"]
    written = (tmp_path / "refs.bib").read_text()
    assert "Nature" in written and "2015" in written, written


def test_a_recovered_doi_with_a_similar_title_three_years_apart_is_another_paper_but_a_written_one_is_not(
    web, tmp_path
):
    view = {"title": "Deep learning: a review", "authors": bibaudit.split_authors("LeCun, Yann"), "year": 2012}
    rec = {
        "title": "Deep learning",
        "authors": bibaudit.split_authors("LeCun, Yann"),
        "year": 2015,
        "source": "crossref",
    }
    assert bibaudit.same_paper(view, rec, written=True) and not bibaudit.same_paper(view, rec)
    assert bibaudit.same_paper(view, {**rec, "source": "datacite"})  # a concept DOI: no year
    assert bibaudit.same_paper({**view, "title": "Deep learning"}, rec)  # equal titles: no year


def test_titles_two_letters_apart_are_equal_to_the_identity_rule_but_never_across_numbers():
    rec = {"title": "Deep learning", "authors": bibaudit.split_authors("LeCun, Yann"), "year": 2015, "source": "crossref"}
    typo = {"title": "Deep leaning", "authors": bibaudit.split_authors("LeCun, Yann"), "year": 2012}
    assert bibaudit.same_paper(typo, rec, written=True) and bibaudit.same_paper({**typo, "title": "Deap leaning"}, rec, written=True)
    assert not bibaudit.same_paper(typo, rec)  # an identifier the user did not write: similar only, years held
    assert bibaudit.same_paper({**typo, "year": 2015}, rec)
    assert not bibaudit.same_paper({**typo, "title": "Deep lean things"}, rec)  # further apart: years held
    gcb = {"title": "Global Carbon Budget 2020", "authors": bibaudit.split_authors("Friedlingstein, Pierre"), "year": 2020}
    later = {**gcb, "title": "Global Carbon Budget 2023", "year": 2023}
    assert not bibaudit.same_paper(later, {**gcb, "source": "crossref"})  # one letter apart, but another number


def test_a_one_letter_edit_keeps_a_written_doi_the_users_own(web, tmp_path, monkeypatch):
    bib = _HWANG_BIB.replace("doi = {10.1126/science.1094515}", f"doi = {{{_SEQUEL}}}")  # its later version's DOI
    _refusing(web, monkeypatch, _sequel_routes(), [f"filter=doi:{_SEQUEL}"])
    first = _audit_text(tmp_path, bib)
    assert [c["ids"].get("doi") for c in _seen(first)] == [_SEQUEL] and "Pluripotent" in (tmp_path / "refs.bib").read_text()
    (tmp_path / "refs.bib").write_text((tmp_path / "refs.bib").read_text().replace("Pluripotent", "Pluripotant"))
    _clear_http_cache()
    web(_sequel_routes())
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    (c,) = _seen(second)
    assert c["rejected"] == [] and c["ids"].get("doi") == _SEQUEL and set(second["status"]) <= {"verified", "corrected", "upgraded"}, (second["status"], c)


def test_a_one_letter_edit_of_a_short_title_keeps_its_doi_through_an_outage(web, tmp_path, monkeypatch):
    routes = [
        ("doi.org/doiRA/10.1038/nature14539", [{"DOI": "10.1038/nature14539", "RA": "Crossref"}]),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("api.crossref.org/works?filter=doi:10.1038/nature14539", {"message": {"items": [_LECUN]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]
    web(routes)
    bib = "@article{l, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning}, journal = {Nature}, year = 2015, doi = {10.1038/nature14539}}\n"
    first = _audit_text(tmp_path, bib)
    assert [c["ids"].get("doi") for c in _seen(first)] == ["10.1038/nature14539"], _seen(first)
    (tmp_path / "refs.bib").write_text((tmp_path / "refs.bib").read_text().replace("Deep learning", "Deep leaning"))
    _clear_http_cache()
    _refusing(web, monkeypatch, routes, ["api.crossref.org"])
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [c["ids"].get("doi") for c in _seen(second)] == ["10.1038/nature14539"], (second["status"], _seen(second))


def test_a_name_with_more_possible_matches_than_the_bound_is_left_as_written():
    record = [{"first": "John", "von": "", "last": "Wang", "jr": ""}] + [
        {"first": f"Xiao{i}", "von": "", "last": "Wang", "jr": ""} for i in range(bibaudit.NAME_CROWD - 1)
    ]
    entry = {"type": "article", "key": "w", "fields": {"title": "t", "author": "Wang, J. and Smith, A."}}
    done, _ = bibaudit.complete_names(entry, [{"source": "crossref", "authors": record}])
    assert done["fields"]["author"].startswith("Wang, John"), done  # one fits among NAME_CROWD Wangs
    record.append({"first": "Xiao99", "von": "", "last": "Wang", "jr": ""})
    done, _ = bibaudit.complete_names(entry, [{"source": "crossref", "authors": record}])
    assert done["fields"]["author"].startswith("Wang, J."), done  # one more: left as written


def test_the_name_index_finds_exactly_the_people_a_linear_scan_finds():
    names = bibaudit.split_authors(
        "Neumann, John and von Neumann, John and Neumann, J. v. and Liu, Ziyin and Ziyin, Liu and Liu, Z. and van der Waals, J. D."
        " and Waals, J. D. and Buzsáki, György and Buzsaki, Gyorgy and Ng, Andrew and Wang, Andrew and Li, Wei"
        " and Wei, Li and Lim, W. and Smith, A. and Smithson, B. and others"
    )
    index = bibaudit._People(names)
    for x in names:
        assert list(index.matches(x)) == [y for y in names if bibaudit._same_person(x, y)], x


def _completed(entry_authors, record):
    entry = {"type": "article", "key": "w", "fields": {"title": "t", "author": entry_authors}}
    done, _ = bibaudit.complete_names(entry, [{"source": "crossref", "authors": bibaudit.split_authors(record)}])
    return done["fields"]["author"]


def test_the_bound_counts_every_person_a_name_could_be_not_one_spelling_at_a_time():
    half = bibaudit.NAME_CROWD // 2
    record = " and ".join(["Wang, John"] + [f"Wang, Xiao{i}" for i in range(half)] + [f"Ng, Andrew{i}" for i in range(half)])
    assert _completed("Wang, J. and Smith, A.", record).startswith("Wang, J. and")  # "Wang" and "Ng": NAME_CROWD + 1


def test_a_byline_name_more_entry_authors_could_be_than_the_bound_is_never_taken_for_one():
    lis = " and ".join(f"Li, X{i}." for i in range(bibaudit.NAME_CROWD + 1))
    assert _completed(f"Wang, J. and {lis}", "Wang, John Li").startswith("Wang, J. and")
    assert _completed("Wang, J. and Li, X0.", "Wang, John Li").startswith("Wang, John Li and")  # a control


def test_a_name_beyond_the_bound_gets_no_conflict_listed():
    def conflicts(n):
        rec = [{"source": "crossref", "authors": bibaudit.split_authors(" and ".join(["Wang, Jian"] + [f"Wang, Xiao{i}" for i in range(n)]))}]
        return bibaudit.name_conflicts(bibaudit.split_authors("Wang, J. and Smith, A."), [*rec, {"source": "arxiv", "authors": bibaudit.split_authors("Wang, Jun")}])

    assert conflicts(bibaudit.NAME_CROWD - 1) and conflicts(bibaudit.NAME_CROWD) == []


def test_titles_three_letters_apart_are_not_one_hand_edit():
    assert bibaudit._typo_equal("Graph nets", "Graph netz") and not bibaudit._typo_equal("Graph nets", "Graph nexyzs")


def test_a_record_with_a_thousand_authors_is_audited_in_seconds(web, tmp_path):
    import copy
    import random
    import time

    rng = random.Random(7)
    surnames = ["Wang", "Li", "Zhang", "Smith", "Müller", "van der Berg", "García", "Nguyen", "Kim", "Rossi"]
    people = [(f"{rng.choice(surnames)}{i % 37 if i % 3 else ''}", f"Given{i} Middle{i}") for i in range(1000)]
    hwang = copy.deepcopy(_CROSSREF_WORKS["10.1126/science.1094515"])
    hwang["author"] = [{"family": s, "given": g, "sequence": "first" if not i else "additional"} for i, (s, g) in enumerate(people)]
    routes = _hwang_doi_only_routes()
    routes[2] = (routes[2][0], {"message": {"items": [hwang]}})
    web(routes)
    authors = " and ".join(f"{s}, {g[0]}. M." for s, g in people)  # initials: every name is completed from the record
    started = time.perf_counter()
    s = _audit_text(tmp_path, re.sub(r"author = \{[^}]*\}", lambda m: f"author = {{{authors}}}", _HWANG_BIB))
    took = time.perf_counter() - started
    assert set(s["status"]) <= {"verified", "corrected"} and "Given999 Middle999" in (tmp_path / "refs.bib").read_text()
    assert took < 15, f"{took:.1f} s for 1000 authors"  # quadratic name matching took minutes


def test_a_5xx_with_a_retry_after_is_a_failed_attempt_and_three_refuse_the_host(tmp_path, monkeypatch):
    net, asked, _sleeps = _net_script(tmp_path, monkeypatch, [(503, 1), (503, 1), (503, 1), b'{"message": {}}'])
    assert net.get_json("https://api.crossref.org/works/10.1/x", ttl=3600) is None
    assert len(asked) == 3 and "api.crossref.org" in net.down, asked


def test_the_store_writes_an_arxiv_id_with_its_version_and_reads_it_back(web, tmp_path):
    web([
        ("export.arxiv.org", _LECUN_ATOM.replace("<arxiv:doi>10.1126/science.1094515</arxiv:doi>", "")),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ])
    bib = "@misc{a, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning}, year = 2015, eprint = {1501.00001v1}, archiveprefix = {arXiv}}\n"
    s = _audit_text(tmp_path, bib)
    assert [c["ids"] for c in _seen(s)] == [{"arxiv": "1501.00001v1"}], _seen(s)
    assert bibaudit._read_ids({"arxiv": "1501.00001v1"}) == {"arxiv": "1501.00001", "arxiv_version": "v1"}


def test_the_first_run_after_a_0105_cache_recovers_identifiers_from_orig_bib_by_key(web, tmp_path):
    import json

    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    from pathlib import Path

    state = Path(first["state"])
    (state / "orig.bib").write_text(_HWANG_BIB)  # the bibliography as 0.10.5 first saw it
    (state / "cache.json").write_text(
        json.dumps({"version": 1, "rules": "0.10.5-3", "entries": {"elsewhere": {"status": "verified"}}})
    )
    bib = tmp_path / "refs.bib"
    bib.write_text(bib.read_text().replace("1669--1674", "1669--1675"))  # no hash matches
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert not s["queue"] and set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_identifiers_are_taken_over_from_a_0105_cache_record_without_orig_bib(web, tmp_path):
    from pathlib import Path

    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB)
    (h,) = _cache_json(first)["entries"]
    (Path(first["state"]) / "orig.bib").unlink()
    _write_cache(
        first,
        {
            "version": 1,
            "rules": "0.10.5-3",
            "entries": {h: {"status": "verified", "ids": {"doi": "10.1126/science.1094515"}}},
        },
    )
    web(_hwang_doi_only_routes())  # Crossref's search finds nothing: only the DOI settles it
    second = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert not second["queue"] and set(second["status"]) <= {"verified", "corrected"}, second["status"]


def test_the_end_of_run_pass_sends_nothing_to_a_refused_host_while_it_resends_to_others(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    w = web(_hwang_doi_only_routes())
    sent = []

    def failing(req, timeout=None):
        if "api.crossref.org/works?filter" in req.full_url:
            sent.append(req.full_url)
            raise _http_error(req, 503)
        if "sparql.dblp.org" in req.full_url:
            sent.append(req.full_url)
            raise _http_error(req, 403)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", failing)
    unknown = "@article{x, author = {Roe, Rui}, title = {Another Paper Entirely}, journal = {Science}, year = 2004}\n"
    _audit_text(tmp_path, _HWANG_BIB + unknown)
    assert sum("api.crossref.org" in u for u in sent) == 3, sent  # refused after three attempts, none in the pass
    assert sum("sparql.dblp.org" in u for u in sent) == 2, sent  # refused once, sent once more by the pass


def test_a_record_that_names_no_author_is_the_entrys_only_under_an_equal_title():
    view = {"title": "Deep learning: a review", "authors": bibaudit.split_authors("LeCun, Yann"), "year": 2015}
    book = {"title": "Deep learning", "authors": [], "year": 2015, "source": "crossref"}
    assert not bibaudit.same_paper(view, book, written=True)
    assert bibaudit.same_paper({**view, "title": "Deep learning"}, book, written=True)


def test_a_doi_list_whose_first_value_is_another_paper_keeps_the_rest(web, tmp_path):
    s, _notes, _urls = _doi_audit(web, tmp_path, _HWANG_BIB)
    data = _cache_json(s)
    data["store"]["h"]["ids"] = {"doi": [_ZENODO, "10.9999/second"]}
    data["store"]["h"]["written"] = []  # identifiers the user never wrote
    data["store"]["h"]["hash"] = "x"
    data["store"]["h"]["title"] = "evidence pluripotent human embryonic stem cell line derived"  # more than a hand edit away
    data["entries"] = {}
    _write_cache(s, data)
    again, _notes, _urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    store = _cache_json(again)["store"]["h"]
    assert store["ids"].get("doi") == ["10.9999/second"] and store["rejected"] == [_ZENODO.lower()], store


def test_an_unread_doi_of_the_entrys_own_stops_its_lookup(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    w = web(_hwang_doi_only_routes())

    def refused(req, timeout=None):
        if "api.crossref.org/works?filter" in req.full_url:
            raise _http_error(req, 403)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", refused)
    s = _audit_text(tmp_path, _HWANG_BIB)
    assert s["status"] == {"unchecked": 1}, s["status"]
    assert not any(
        x in u for u in w.urls for x in ("query.bibliographic", "sparql.dblp.org", "openreview", "export.arxiv.org")
    ), w.urls


def test_an_arxiv_id_the_user_wrote_whose_record_has_the_same_author_list_is_the_entrys_whatever_the_title():
    view = {
        "title": "Learning deep architectures",
        "authors": bibaudit.split_authors("LeCun, Yann and Bengio, Yoshua"),
        "year": 2012,
    }
    renamed = {
        "title": "Deep learning",
        "authors": bibaudit.split_authors("LeCun, Yann and Bengio, Yoshua"),
        "year": 2015,
        "source": "arxiv",
    }
    assert bibaudit.title_match(view["title"], renamed["title"]) == "none"
    assert bibaudit.same_paper(view, renamed, written=True) and not bibaudit.same_paper(view, renamed)
    assert not bibaudit.same_paper(view, {**renamed, "source": "crossref"}, written=True)  # a DOI: another paper


def test_a_published_version_the_registry_links_is_the_preprints_whatever_its_title_and_year(tmp_path, monkeypatch):
    pub = {**_LECUN, "title": ["A Completely Renamed Journal Version"], "issued": {"date-parts": [[2019]]}}
    net, _asked = _net(tmp_path, monkeypatch, [__import__("json").dumps({"message": {"items": [pub]}}).encode()])
    view = {"title": "Deep learning", "authors": bibaudit.split_authors("LeCun, Yann and Bengio, Yoshua"), "year": 2012}
    preprint = {"extra": {"relation": {"is-preprint-of": [{"id": "10.1038/nature14539", "id-type": "doi"}]}}}
    got = bibaudit._published_of(net, view, preprint)
    assert got and got["doi"] == "10.1038/nature14539", got


def test_a_retracted_articles_title_is_written_without_the_publishers_mark():
    title = "Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental disorder in children"
    rec = bibaudit._crossref_record({
        "DOI": "10.1016/s0140-6736(97)11096-0",
        "type": "journal-article",
        "title": [f"RETRACTED: {title}"],
        "author": [{"given": "A. J.", "family": "Wakefield"}],
        "container-title": ["The Lancet"],
        "published": {"date-parts": [[1998]]},
    })
    entry = {
        "type": "article",
        "key": "w",
        "fields": {
            "author": "Wakefield, A. J.",
            "title": title.replace("colitis", "colitus"),
            "journal": "The Lancet",
            "year": "1998",
        },
    }
    fixed, _ = bibaudit.apply_record(entry, {"status": "verified", "record": rec, "ids": {}}, [])
    assert fixed["fields"]["title"].strip("{}").startswith("Ileal-lymphoid-nodular"), fixed["fields"]["title"]
    assert "colitis" in fixed["fields"]["title"]


def test_a_doi_the_user_wrote_stays_theirs_after_a_run_that_could_not_read_it(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    routes = [
        ("doi.org/doiRA/10.1038", [{"DOI": _OTHER_DOI, "RA": "Crossref"}]),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("filter=doi:10.1038", {"message": {"items": [{**_LECUN, "issued": {"date-parts": [[2015, 5, 27]]}}]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]
    _refusing(web, monkeypatch, routes, ["filter=doi:10.1038"])
    first = _audit_text(tmp_path, _PREPRINT_WITH_JOURNAL_DOI)
    assert first["status"] == {"unchecked": 1}, first["status"]
    web(routes)  # the .bib as written no longer carries the DOI: the store's, found by hash, is still the user's
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert set(s["status"]) <= {"verified", "corrected"} and [c["rejected"] for c in _seen(s)] == [[]], (
        s["status"],
        _seen(s),
    )


def test_a_doi_taken_over_from_a_0105_cache_record_is_the_users(web, tmp_path):
    from pathlib import Path

    routes = [
        ("doi.org/doiRA/10.1038", [{"DOI": _OTHER_DOI, "RA": "Crossref"}]),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("filter=doi:10.1038", {"message": {"items": [{**_LECUN, "issued": {"date-parts": [[2015, 5, 27]]}}]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ]
    web(routes)
    bib = tmp_path / "refs.bib"
    no_doi = _PREPRINT_WITH_JOURNAL_DOI.replace(", doi = {10.1038/nature14539}", "")
    first = _audit_text(tmp_path, no_doi)
    (Path(first["state"]) / "orig.bib").unlink()
    bib.write_text(no_doi)
    h = bibaudit.content_hash(bibaudit._prepare(bibaudit.parse_bib(no_doi)["entries"][0])[0])
    _write_cache(
        first, {"version": 1, "rules": "0.10.5-3", "entries": {h: {"status": "verified", "ids": {"doi": _OTHER_DOI}}}}
    )
    web(routes)
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert set(s["status"]) <= {"verified", "corrected"}, s["status"]


def test_an_unread_arxiv_id_of_the_entrys_own_stops_its_lookup(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    w = web([])

    def failing(req, timeout=None):
        if "api.datacite.org" in req.full_url or "export.arxiv.org" in req.full_url:
            raise _http_error(req, 403)
        return w(req, timeout)

    monkeypatch.setattr(bibaudit.urllib.request, "urlopen", failing)
    s = _audit_text(tmp_path, _ARXIV_BIB % "1706.03762")
    assert s["status"] == {"unchecked": 1}, s["status"]
    assert not any(x in u for u in w.urls for x in ("query.bibliographic", "sparql.dblp.org", "openreview")), w.urls


def test_a_dataset_or_software_record_is_never_the_same_work_as_an_article():
    dataset = {
        "title": "Deep learning",
        "authors": bibaudit.split_authors("LeCun, Yann"),
        "year": 2015,
        "type": "misc",
        "source": "datacite",
        "extra": {"resource_type": "Dataset"},
    }
    article = {
        "title": "Deep learning",
        "authors": bibaudit.split_authors("LeCun, Yann"),
        "year": 2015,
        "type": "article",
    }
    assert not bibaudit.same_paper(article, dataset, written=True) and not bibaudit.same_paper(dataset, article)
    assert bibaudit.same_paper({**article, "type": "misc"}, dataset, written=True)


def test_a_zenodo_dataset_entry_stays_the_dataset_though_a_paper_about_it_shares_its_title(web, tmp_path):
    paper = {
        "DOI": "10.1371/journal.pone.0196391",
        "type": "journal-article",
        "title": [_ZENODO_TITLE.replace("{", "").replace("}", "") + ": a study"],
        "author": [{"given": a.split(", ")[1], "family": a.split(", ")[0]} for a in _ZENODO_AUTHORS.split(" and ")[:2]],
        "container-title": ["PLOS ONE"],
        "issued": {"date-parts": [[2026]]},
    }
    s, notes, _urls = _doi_audit(
        web, tmp_path, _ZENODO_BIB, extra_routes=[("query.bibliographic", {"message": {"items": [paper]}})]
    )
    assert s["status"] == {"verified": 1}, (s["status"], notes)
    assert "PLOS" not in (tmp_path / "refs.bib").read_text()


def test_an_arxiv_doi_is_read_as_the_arxiv_id_and_takes_the_preprint_upgrade_path():
    entry = {
        "type": "misc",
        "key": "v",
        "fields": {"title": "Attention Is All You Need", "doi": "10.48550/arXiv.1706.03762"},
    }
    assert bibaudit.identifiers(entry) == {"arxiv": "1706.03762"}


def test_a_preprint_servers_datacite_record_does_not_settle_its_entry_against_the_published_version(web, tmp_path):
    import copy

    rec = copy.deepcopy(_RA["datacite"][_ZENODO])
    rec["data"]["attributes"]["types"] = {"resourceTypeGeneral": "Preprint"}
    a = rec["data"]["attributes"]
    published = {
        "DOI": "10.9999/published",
        "type": "journal-article",
        "title": [a["titles"][0]["title"]],
        "author": [{"given": c.get("givenName"), "family": c.get("familyName")} for c in a["creators"]],
        "container-title": ["Journal of Process Control"],
        "issued": {"date-parts": [[a.get("publicationYear") or 2026]]},
    }
    s, notes, _urls = _doi_audit(
        web,
        tmp_path,
        _ZENODO_BIB,
        extra_routes=[
            (f"api.datacite.org/dois/{_ZENODO}", rec),
            ("query.bibliographic", {"message": {"items": [published]}}),
        ],
    )
    assert "Journal of Process Control" in (tmp_path / "refs.bib").read_text(), (s["status"], notes)
    assert not any(c.get("confirmed_by") for c in _cache_entries(s)), _cache_entries(s)


def test_an_entry_typed_dataset_or_software_is_never_the_same_work_as_an_article():
    article = {
        "title": "Deep learning",
        "authors": bibaudit.split_authors("LeCun, Yann"),
        "year": 2015,
        "type": "article",
    }
    for kind in ("dataset", "software"):
        assert not bibaudit.same_paper({**article, "type": kind}, article, written=True), kind


# ── final review round: per-identifier provenance, data types, scripts, pulled titles, review DOIs ──

_SEMI = _cr_item(
    "10.9999/semi", "journal-article", "Semi-supervised learning with ladder networks", ["John Smith", "Jane Doe"], 2020,
    **{"container-title": ["Journal of Testing"], "volume": "1", "page": "1-10"},
)
_SELF = _cr_item(
    "10.9999/self", "journal-article", "Self-supervised learning with ladder networks", ["John Smith", "Jane Doe"], 2023,
    **{"container-title": ["Journal of Testing"], "volume": "4", "page": "50-60"},
)


def _sibling_routes():
    return [
        ("doi.org/doiRA/", [{"DOI": "10.9999/semi", "RA": "Crossref"}, {"DOI": "10.9999/self", "RA": "Crossref"}]),
        ("filter=doi:10.9999/semi", {"message": {"items": [_SEMI]}}),
        ("filter=doi:10.9999/self", {"message": {"items": [_SELF]}}),
        ("api.crossref.org/works?", {"message": {"items": [_SELF]}}),
    ]


def test_a_written_doi_is_not_carried_to_a_sibling_paper_two_letters_and_three_years_away(web, tmp_path):
    web(_sibling_routes())
    bib = (
        "@article{s, author = {Smith, John and Doe, Jane}, title = {Semi-supervised learning with ladder networks},"
        " journal = {Journal of Testing}, year = 2020, volume = 1, pages = {1--10}, doi = {10.9999/semi}}\n"
    )
    _audit_text(tmp_path, bib)
    path = tmp_path / "refs.bib"
    edited = path.read_text().replace("Semi-supervised", "Self-supervised").replace("2020", "2023")
    path.write_text(edited.replace("{1}", "{4}").replace("1--10", "50--60"))
    _clear_http_cache()
    web(_sibling_routes())
    s = bibaudit.audit(path, run_tidy=False, run_validate=False)
    f = _written(tmp_path)
    assert "Self" in f["title"] and f["year"] == "2023", (s["status"], f)
    assert [c["ids"].get("doi") for c in _seen(s)] == ["10.9999/self"], _seen(s)


def test_a_recovered_doi_an_internal_error_left_unchecked_is_stored_unverified(web, tmp_path, monkeypatch):
    _sequel_then_hwang(web, tmp_path)
    web(_sequel_routes())
    real = bibaudit.lookup_entry

    def boom(*a, **k):
        raise RuntimeError("synthetic internal error")

    monkeypatch.setattr(bibaudit, "lookup_entry", boom)
    failed = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [c.get("unverified") for c in _seen(failed)] == [[_SEQUEL]], _seen(failed)
    monkeypatch.setattr(bibaudit, "lookup_entry", real)
    _clear_http_cache()
    web(_sequel_routes())
    bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert _written(tmp_path)["year"] == "2004" and "Revisited" not in _written(tmp_path)["title"], _written(tmp_path)


@pytest.mark.parametrize("kind", ["dataset", "software"])
def test_a_dataset_or_software_entry_is_never_turned_into_the_article_its_doi_names(web, tmp_path, kind):
    import json

    web(_lecun_routes())
    s = _audit_text(
        tmp_path,
        f"@{kind}{{l, author = {{LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}}, title = {{Deep learning}},"
        " year = 2015, howpublished = {Zenodo}, doi = {10.1038/nature14539}}\n",
    )
    entry = bibaudit.parse_bib((tmp_path / "refs.bib").read_text())["entries"][0]
    assert entry["type"] != "article" and "journal" not in entry["fields"], (s["status"], entry)
    assert "10.1038/nature14539" not in json.dumps([c["ids"] for c in _seen(s)]), _seen(s)


_SCRIPTS = {
    "cyrillic": ("10.9999/cyr", "Глубокое обучение в физике", [("Иван", "Иванов"), ("Пётр", "Петров")], "Иванов, Иван and Петров, Пётр"),
    "cyrillic-one": ("10.9999/cyr1", "Глубокое обучение в физике", [("Иван", "Иванов")], "Иванов, Иван"),
    "greek": ("10.9999/gr", "Βαθιά μάθηση στη φυσική", [("Γιώργος", "Παπαδόπουλος")], "Παπαδόπουλος, Γιώργος"),
    "cjk": ("10.9999/cjk", "深度学习在物理中的应用", [("伟", "王")], "王, 伟"),
}


def _script_routes(case):
    doi, title, auth, _ = _SCRIPTS[case]
    item = _cr_item(doi, "journal-article", title, ["X Y"], 2019, **{"container-title": ["Журнал"], "volume": "1", "page": "1-10"})
    item["author"] = [{"given": g, "family": f} for g, f in auth]
    return [("doi.org/doiRA/", [{"DOI": doi, "RA": "Crossref"}]), (f"filter=doi:{doi}", {"message": {"items": [item]}}), ("api.crossref.org/works?", {"message": {"items": [item]}})]


@pytest.mark.parametrize("case", list(_SCRIPTS))
def test_a_title_and_byline_in_another_script_keep_their_own_doi(web, tmp_path, case):
    doi, title, _, authors = _SCRIPTS[case]
    web(_script_routes(case))
    bib = f"@article{{k, author = {{{authors}}}, title = {{{title}}}, journal = {{Журнал}}, year = 2019, volume = 1, pages = {{1--10}}, doi = {{{doi}}}}}\n"
    s = _audit_text(tmp_path, bib)
    notes = [x for n in s["notices"] + s["queue"] for x in n["notices"]]
    assert set(s["status"]) <= {"verified", "corrected"} and [c["ids"].get("doi") for c in _seen(s)] == [doi], (s["status"], notes)


def test_a_title_tokenised_in_another_script_keeps_its_words():
    assert bibaudit.title_tokens("Глубокое обучение в физике") == ("глубокое", "обучение", "в", "физике")
    assert bibaudit.title_tokens("深度学习") == ("深", "度", "学", "习")
    assert bibaudit.surname({"last": "Иванов"}) == "иванов"


@pytest.mark.parametrize("authors", ["Smith, Ann", "Smith, Ann and others"])
def test_a_doi_whose_record_title_carries_the_retraction_mark_is_still_the_entrys(web, tmp_path, authors):
    it = _cr_item(
        "10.1016/j.x.2010.01.001", "journal-article", "RETRACTED: Graphene oxide membranes for water filtration",
        ["Ann Smith", "Bob Jones", "Cy Brown"], 2010, **{"container-title": ["Some Elsevier Journal"], "volume": "5", "page": "1-9"},
    )
    web([("doi.org/doiRA/", [{"DOI": it["DOI"], "RA": "Crossref"}]), (f"filter=doi:{it['DOI']}", {"message": {"items": [it]}}), ("api.crossref.org/works?", {"message": {"items": [it]}})])
    s = _audit_text(
        tmp_path,
        f"@article{{k, author = {{{authors}}}, title = {{Graphene oxide membranes for water filtration}}, journal = {{Some Elsevier Journal}},"
        f" year = 2010, volume = 5, pages = {{1--9}}, doi = {{{it['DOI']}}}}}\n",
    )
    notes = [x for n in s["notices"] + s["queue"] for x in n["notices"]]
    assert [c["ids"].get("doi") for c in _seen(s)] == [it["DOI"]] and not any("another paper" in x for x in notes), notes
    assert any("retract" in x.lower() for x in notes), notes


def test_a_datacite_doi_given_on_review_settles_its_entry_as_written(web, tmp_path):
    import copy

    later = copy.deepcopy(_RA["datacite"][_ZENODO])
    later["data"]["attributes"]["publicationYear"] = 2027  # the concept DOI's latest version
    routes = [(f"api.datacite.org/dois/{_ZENODO}", later)]
    without = _ZENODO_BIB.replace(f", doi = {{{_ZENODO}}}", "")  # no DOI: no source knows the entry
    first, _notes, _urls = _doi_audit(web, tmp_path, without, extra_routes=routes)
    assert first["queue"], first["status"]
    before = _written(tmp_path)
    bibaudit.resolve(tmp_path / "refs.bib", first["queue"][0]["key"], doi=_ZENODO, note="the concept DOI")
    _clear_http_cache()
    s, notes, _urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text(), extra_routes=routes)
    assert not s["queue"] and s["levels"] == {"final": 1}, (s["status"], notes)
    assert _written(tmp_path) == before and [c["ids"].get("doi") for c in _seen(s)] == [_ZENODO.lower()], _seen(s)


def test_a_written_doi_of_another_paper_by_the_same_two_authors_is_another_paper(web, tmp_path):
    other = _cr_item("10.9999/other", "journal-article", "Bayesian inference for river delta sediment transport", ["John Smith", "Jane Doe"], 2020, **{"container-title": ["Journal of Testing"]})
    web([("doi.org/doiRA/", [{"DOI": "10.9999/other", "RA": "Crossref"}]), ("filter=doi:10.9999/other", {"message": {"items": [other]}}), ("api.crossref.org/works?", {"message": {"items": []}})])
    s = _audit_text(
        tmp_path,
        "@article{s, author = {Smith, John and Doe, Jane}, title = {Semi-supervised learning with ladder networks},"
        " journal = {Journal of Testing}, year = 2020, doi = {10.9999/other}}\n",
    )
    notes = [x for n in s["notices"] + s["queue"] for x in n["notices"]]
    assert any(x.startswith("DOI 10.9999/other is another paper") for x in notes), notes
    assert "Semi-supervised" in _written(tmp_path)["title"], _written(tmp_path)


def test_a_written_doi_is_held_to_the_written_rule_when_its_update_marks_are_read(web, tmp_path):
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB.replace("doi = {10.1126/science.1094515}", f"doi = {{{_SEQUEL}}}"))  # its later version's DOI
    bibaudit.resolve(bib, "h", accept=True, note="kept as written")  # the entry as is; its DOI is then read for marks
    web(_sequel_routes())
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    notes = [x for n in s["notices"] + s["queue"] for x in n["notices"]]
    assert [c["ids"].get("doi") for c in _seen(s)] == [_SEQUEL] and not any("another paper" in x for x in notes), notes


def test_orig_bib_says_a_doi_is_the_users_when_the_store_does_not(web, tmp_path, monkeypatch):
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB.replace("doi = {10.1126/science.1094515}", f"doi = {{{_SEQUEL}}}"))  # its later version's DOI
    _refusing(web, monkeypatch, _sequel_routes(), [f"filter=doi:{_SEQUEL}"])
    first = bibaudit.audit(bib, run_tidy=False, run_validate=False)  # unread: the entry kept as written
    data = _cache_json(first)
    (k,) = data["store"]
    data["store"][k].pop("written")  # a store an earlier build or another tool wrote
    _write_cache(first, data)
    bib.write_text(bib.read_text().replace("Pluripotent", "Pluripotant"))
    _clear_http_cache()
    web(_sequel_routes())
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert [(c["ids"].get("doi"), c["rejected"]) for c in _seen(s)] == [(_SEQUEL, [])], (s["status"], _seen(s))


def test_the_store_says_a_doi_is_the_users_when_it_was_written_after_orig_bib(web, tmp_path, monkeypatch):
    bib = tmp_path / "refs.bib"
    bib.write_text(_HWANG_BIB.replace(", doi = {10.1126/science.1094515}", ""))  # orig.bib: no DOI
    _refusing(web, monkeypatch, _sequel_routes(), ["api.crossref.org"])
    bibaudit.audit(bib, run_tidy=False, run_validate=False)
    text = bib.read_text()
    bib.write_text(text[: text.rindex("}")].rstrip().rstrip(",") + f",\n  doi = {{{_SEQUEL}}}\n}}\n")  # added by hand
    _clear_http_cache()
    second = bibaudit.audit(bib, run_tidy=False, run_validate=False)  # still unread: kept as written
    assert [c.get("written") for c in _seen(second)] == [["doi"]], _seen(second)
    bib.write_text(bib.read_text().replace("Pluripotent", "Pluripotant"))
    _clear_http_cache()
    web(_sequel_routes())
    s = bibaudit.audit(bib, run_tidy=False, run_validate=False)
    assert [(c["ids"].get("doi"), c["rejected"]) for c in _seen(s)] == [(_SEQUEL, [])], (s["status"], _seen(s))


def test_a_subtitle_and_a_typo_added_by_hand_leave_the_titles_similar():
    rec = {"title": "Deep learning", "authors": bibaudit.split_authors("LeCun, Yann"), "year": 2015, "source": "crossref"}
    edited = {"title": "Deep leaning: a review", "authors": bibaudit.split_authors("LeCun, Yann"), "year": 2015}
    assert bibaudit.same_paper(edited, rec) and not bibaudit.same_paper({**edited, "year": 2012}, rec)
    assert not bibaudit.same_paper({**edited, "title": "Go: a review"}, {**rec, "title": "Ga"})  # a one-word main title


def test_names_in_another_script_match_swapped_or_with_a_particle_spelled_differently():
    swapped = bibaudit.split_name("Иван, Иванов"), bibaudit.split_name("Иванов, Иван")
    particle = bibaudit.split_name("ф. Нейман, И."), bibaudit.split_name("фон Нейман, И.")
    assert bibaudit._same_person(*swapped) and bibaudit._same_person(*particle)


def test_a_doi_an_upgrade_put_in_place_of_the_users_is_not_marked_written(web, tmp_path):
    preprint = _cr_item(
        "10.1101/2014.01.01.000001", "posted-content", "Deep learning", ["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"], 2014,
        subtype="preprint", relation={"is-preprint-of": [{"id": "10.1038/nature14539", "id-type": "doi"}]},
    )
    web([
        ("doi.org/doiRA/", [{"DOI": "10.1101/2014.01.01.000001", "RA": "Crossref"}, {"DOI": "10.1038/nature14539", "RA": "Crossref"}]),
        ("filter=doi:10.1101/2014.01.01.000001", {"message": {"items": [preprint]}}),
        ("filter=doi:10.1038/nature14539", {"message": {"items": [_LECUN]}}),
        ("api.crossref.org/journals", {"message": {"items": [{"container-title": ["Nature"]}]}}),
        ("api.crossref.org/works?", {"message": {"items": []}}),
    ])
    s = _audit_text(
        tmp_path,
        "@article{l, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep learning},"
        " journal = {bioRxiv}, year = 2014, doi = {10.1101/2014.01.01.000001}}\n",
    )
    assert [(c["ids"].get("doi"), c["written"]) for c in _seen(s)] == [("10.1038/nature14539", [])], (s["status"], _seen(s))


def test_a_doi_given_on_review_is_marked_written(web, tmp_path):
    web(_hwang_doi_only_routes())
    first = _audit_text(tmp_path, _HWANG_BIB.replace(", doi = {10.1126/science.1094515}", ""))
    assert first["queue"], first["status"]  # Crossref's search finds nothing
    bibaudit.resolve(tmp_path / "refs.bib", "h", doi="10.1126/science.1094515", note="the paper")
    web(_hwang_doi_only_routes())
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert [(c["ids"].get("doi"), c["written"]) for c in _seen(s)] == [("10.1126/science.1094515", ["doi"])], _seen(s)


def test_a_trusted_doi_whose_record_is_unread_stops_the_lookup(web, tmp_path, monkeypatch):
    _nosleep(monkeypatch)
    web(_hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]))  # found by Crossref's search: not the user's
    first = _audit_text(tmp_path, _HWANG_BIB.replace(", doi = {10.1126/science.1094515}", ""))
    data = _cache_json(first)
    data["entries"] = {}  # looked up again, the entry unchanged
    _write_cache(first, data)
    _clear_http_cache()
    w = _refusing(web, monkeypatch, _hwang_routes(_CROSSREF_WORKS["10.1126/science.1094515"]), ["filter=doi:"])
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    assert s["status"] == {"unchecked": 1} and not any("query.bibliographic" in u for u in w.urls), (s["status"], w.urls)


def test_two_short_titles_one_number_apart_are_two_works():
    gpt3 = {"title": "GPT-3", "authors": bibaudit.split_authors("Radford, Alec"), "year": 2020}
    gpt2 = {"title": "GPT-2", "authors": bibaudit.split_authors("Radford, Alec"), "year": 2019, "source": "crossref"}
    assert not bibaudit.same_paper(gpt3, gpt2) and not bibaudit.same_paper(gpt3, gpt2, written=True)
    assert bibaudit.same_paper({**gpt3, "title": "GTP-2"}, gpt2, written=True)  # a typo, the number kept


# ── readiness round: the given kind kept, an own DataCite DOI settles, LaTeX Greek, pulled titles, numbered parts ──


def _state_of(tmp_path):
    return {"state": str(bibaudit.state_dir(tmp_path / "refs.bib"))}


def _rerun(tmp_path, rules_change=False):
    if rules_change:
        data = _cache_json(_state_of(tmp_path))
        data["rules"] = "older"
        _write_cache(_state_of(tmp_path), data)
    _clear_http_cache()
    return bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)


@pytest.mark.parametrize("doi", ["", ", doi = {10.1038/nature14539}"])
@pytest.mark.parametrize("kind", ["dataset", "software"])
@pytest.mark.parametrize("rules_change", [False, True])
def test_an_entry_given_as_dataset_or_software_stays_one_on_every_later_run(web, tmp_path, kind, doi, rules_change):
    web(_lecun_routes())
    _audit_text(
        tmp_path,
        f"@{kind}{{l, author = {{LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}}, title = {{Deep learning}},"
        f" year = 2015, howpublished = {{Zenodo}}{doi}}}\n",
    )
    web(_lecun_routes())
    s = _rerun(tmp_path, rules_change)
    entry = bibaudit.parse_bib((tmp_path / "refs.bib").read_text())["entries"][0]
    assert entry["type"] != "article" and "journal" not in entry["fields"], (s["status"], entry)


@pytest.mark.parametrize("given", ["@dataset{", "@misc{"])
def test_an_own_datacite_software_doi_settles_its_entry_whatever_a_search_finds(web, tmp_path, given):
    import copy

    later = copy.deepcopy(_RA["datacite"][_ZENODO])
    later["data"]["attributes"]["publicationYear"] = 2027  # the concept DOI's latest version
    article = _cr_item(
        "10.9999/caco3-article", "journal-article",
        "CaCO3-PINN: A Standalone Process Simulator and NumPy Inference Engine for Calcium Carbonate Crystallization Fouling",
        ["Samuel Jorge Marques Cartaxo", "Filipe Fonseca Saboia"], 2026, **{"container-title": ["Journal of Fouling"]},
    )
    routes = [(f"api.datacite.org/dois/{_ZENODO}", later), ("api.crossref.org/works?", {"message": {"items": [article]}})]
    text = _ZENODO_BIB.replace("@misc{", given)
    for _ in range(2):
        _clear_http_cache()
        s, notes, _urls = _doi_audit(web, tmp_path, text, extra_routes=routes)
        text = (tmp_path / "refs.bib").read_text()
        entry = bibaudit.parse_bib(text)["entries"][0]
        assert entry["type"] != "article" and "journal" not in entry["fields"], (s["status"], entry, notes)
        assert [c["ids"].get("doi") for c in _seen(s)] == [_ZENODO.lower()] and not s["queue"], (s["status"], _seen(s))


@pytest.mark.parametrize(
    "entry_title, record_title",
    [
        ("Interferon-$\\gamma$ and {TNF}-$\\alpha$ in sepsis", "Interferon-γ and TNF-α in sepsis"),
        ("Interferon-γ and TNF-α in sepsis", "Interferon-$\\gamma$ and TNF-$\\alpha$ in sepsis"),
        ("A $\\kappa$-$\\epsilon$ model of mixing", "A κ-ε model of mixing"),
    ],
)
def test_greek_letters_compare_the_same_written_in_latex_or_unicode(entry_title, record_title):
    assert bibaudit.title_tokens(entry_title) == bibaudit.title_tokens(record_title)


def test_a_title_with_latex_greek_keeps_its_doi_against_a_unicode_record(web, tmp_path):
    it = _cr_item(
        "10.1016/j.cyto.2010.01.001", "journal-article", "Interferon-γ and TNF-α in sepsis",
        ["Ann Smith", "Bob Jones"], 2010, **{"container-title": ["Cytokine"], "volume": "5", "page": "1-9"},
    )
    web([("doi.org/doiRA/", [{"DOI": it["DOI"], "RA": "Crossref"}]), (f"filter=doi:{it['DOI']}", {"message": {"items": [it]}}), ("api.crossref.org/works?", {"message": {"items": [it]}})])
    s = _audit_text(
        tmp_path,
        "@article{k, author = {Smith, Ann and Jones, Bob}, title = {Interferon-$\\gamma$ and {TNF}-$\\alpha$ in sepsis},"
        f" journal = {{Cytokine}}, year = 2010, volume = 5, pages = {{1--9}}, doi = {{{it['DOI']}}}}}\n",
    )
    assert [c["ids"].get("doi") for c in _seen(s)] == [it["DOI"]], (s["status"], _seen(s))


def _pulled(title, prefix="RETRACTED: ", doi="10.1016/j.x.2010.01.001", authors=("Ann Smith", "Bob Jones", "Cy Brown")):
    it = _cr_item(doi, "journal-article", prefix + title, list(authors), 2010, **{"container-title": ["Some Journal"], "volume": "5", "page": "1-9"})
    return it, [("doi.org/doiRA/", [{"DOI": doi, "RA": "Crossref"}]), (f"filter=doi:{doi}", {"message": {"items": [it]}}), ("api.crossref.org/works?", {"message": {"items": [it]}})]


@pytest.mark.parametrize("title", ["Graphene oxide membranes for water filtration", "Graphene membranes"])
def test_an_entry_without_a_doi_is_found_by_search_under_its_pulled_title(web, tmp_path, title):
    it, routes = _pulled(title)
    web(routes)
    s = _audit_text(
        tmp_path,
        f"@article{{k, author = {{Smith, Ann and Jones, Bob and Brown, Cy}}, title = {{{title}}}, journal = {{Some Journal}},"
        " year = 2010, volume = 5, pages = {1--9}}\n",
    )
    notes = [x for n in s["notices"] + s["queue"] for x in n["notices"]]
    assert [c["ids"].get("doi") for c in _seen(s)] == [it["DOI"]] and any("retract" in x.lower() for x in notes), (s["status"], notes)


@pytest.mark.parametrize("record_prefix", ["Notice of Retraction: ", "RETRACTED: "])
def test_an_entry_that_copied_ieees_notice_of_retraction_keeps_its_doi_and_reports_it(web, tmp_path, record_prefix):
    it, routes = _pulled("Graphene membranes", record_prefix, "10.1109/icx.2010.1", ("Ann Smith", "Bob Jones"))
    web(routes)
    s = _audit_text(
        tmp_path,
        "@inproceedings{k, author = {Smith, Ann and Jones, Bob}, title = {Notice of Retraction: Graphene membranes},"
        " booktitle = {Some Journal}, year = 2010, pages = {1--9}, doi = {10.1109/icx.2010.1}}\n",
    )
    notes = [x for n in s["notices"] + s["queue"] for x in n["notices"]]
    assert [c["ids"].get("doi") for c in _seen(s)] == [it["DOI"]] and not any("another paper" in x for x in notes), notes
    assert any("retract" in x.lower() for x in notes), notes


def test_an_arxiv_doi_given_on_review_takes_the_preprint_path(web, tmp_path):
    garbled = "@misc{v, author = {Vaswani, Ashish}, title = {Atention al you nee}, year = 2017}\n"
    routes = [
        ("doi.org/doiRA/10.48550", [{"DOI": "10.48550/arxiv.1706.03762", "RA": "DataCite"}]),
        ("api.datacite.org/dois/10.48550/arxiv.1706.03762", {"data": _ARXIV_ATTENTION}),
        ("doi:(10.48550/arxiv.1706.03762", {"data": [_ARXIV_ATTENTION]}),
    ]
    web(routes)
    first = _audit_text(tmp_path, garbled)
    assert first["queue"], first["status"]
    bibaudit.resolve(tmp_path / "refs.bib", "v", doi="10.48550/arXiv.1706.03762", note="the arXiv DOI")
    web(routes)
    s = bibaudit.audit(tmp_path / "refs.bib", run_tidy=False, run_validate=False)
    f = _written(tmp_path)
    assert f["title"] == "Attention Is All You Need" and f.get("eprint") == "1706.03762", (s["status"], f)


@pytest.mark.parametrize(
    "a, b",
    [("Deep learning, part 1", "Deep learning, part 2"), ("Deep learning II", "Deep learning III"), ("The ResNet 50 model", "The ResNet 101 model")],
)
def test_titles_that_differ_in_a_number_never_match(a, b):
    assert bibaudit.title_match(a, b) == "none"
    rec = {"title": b, "authors": bibaudit.split_authors("LeCun, Yann"), "year": 2015, "source": "crossref"}
    view = {"title": a, "authors": bibaudit.split_authors("LeCun, Yann"), "year": 2015}
    assert bibaudit.same_work(view, rec) == "no" and not bibaudit.same_paper(view, rec, written=True)


@pytest.mark.parametrize("creators", [[], [{"familyName": "Someone", "givenName": "Else"}]])
def test_a_datacite_doi_given_on_review_and_not_taken_says_why(web, tmp_path, creators):
    import copy

    rec = copy.deepcopy(_RA["datacite"][_ZENODO])
    rec["data"]["attributes"]["creators"] = creators
    first, _notes, _urls = _doi_audit(web, tmp_path, _ZENODO_BIB.replace(f", doi = {{{_ZENODO}}}", "").replace(f"doi = {{{_ZENODO}}}", ""), extra_routes=[(f"api.datacite.org/dois/{_ZENODO}", rec)])
    bibaudit.resolve(tmp_path / "refs.bib", first["queue"][0]["key"] if first["queue"] else "z", doi=_ZENODO, note="the DOI")
    _clear_http_cache()
    _s, notes, _urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text(), extra_routes=[(f"api.datacite.org/dois/{_ZENODO}", rec)])
    assert any(x.startswith(f"DOI {_ZENODO} given on review not taken") for x in notes), notes


def test_an_entry_rekeyed_and_edited_at_once_keeps_its_stored_doi(web, tmp_path):
    article = _cr_item(
        "10.9999/caco3-article", "journal-article",
        "CaCO3-PINN: A Standalone Process Simulator and NumPy Inference Engine for Calcium Carbonate Crystallization Fouling",
        ["Samuel Jorge Marques Cartaxo", "Filipe Fonseca Saboia"], 2026, **{"container-title": ["Journal of Fouling"]},
    )
    routes = [("api.crossref.org/works?", {"message": {"items": [article]}})]
    _doi_audit(web, tmp_path, _ZENODO_BIB, extra_routes=routes)
    text = (tmp_path / "refs.bib").read_text()
    assert "@misc{z," in text and "Fouling" in text
    edited = text.replace("@misc{z,", "@misc{Cartaxo2026CaCO3,").replace("Fouling", "Fouling: the simulator")
    _clear_http_cache()
    s, notes, _urls = _doi_audit(web, tmp_path, edited, extra_routes=routes)
    entry = bibaudit.parse_bib((tmp_path / "refs.bib").read_text())["entries"][0]
    assert "journal" not in entry["fields"] and [c["ids"].get("doi") for c in _seen(s) if c.get("ids")][-1:] == [_ZENODO.lower()], (s["status"], entry, notes)


def test_two_records_left_behind_that_an_entry_rekeyed_and_edited_could_be_give_it_nothing(web, tmp_path):
    import copy
    import json

    _doi_audit(web, tmp_path, _ZENODO_BIB)
    data = _cache_json(_state_of(tmp_path))
    twin = {**copy.deepcopy(data["store"]["z"]), "ids": {"doi": "10.9999/twin"}, "written": ["doi"]}
    data["store"] = {"a-twin": twin, **data["store"]}  # another record the entry could be, met first
    data["entries"] = {}
    _write_cache(_state_of(tmp_path), data)
    edited = (tmp_path / "refs.bib").read_text().replace("@misc{z,", "@misc{Cartaxo2026CaCO3,").replace("Fouling", "Fouling: the simulator")
    _clear_http_cache()
    s, _notes, _urls = _doi_audit(web, tmp_path, edited)
    assert "10.9999/twin" not in json.dumps([c.get("ids") for k, c in _cache_json(s)["store"].items() if k == "Cartaxo2026CaCO3"]), _cache_json(s)["store"]


def test_a_number_inside_a_word_keeps_two_titles_apart():
    assert not bibaudit._typo_equal("ResNet50 features for retrieval", "ResNet51 features for retrieval")
    assert bibaudit._typo_equal("ResNet50 features for retrieval", "ResNet50 featurs for retrieval")


def test_two_entries_that_swap_keys_keep_their_own_dois(web, tmp_path):
    _doi_audit(web, tmp_path, _HWANG_BIB + _ZENODO_BIB)
    text = (tmp_path / "refs.bib").read_text()
    assert "@article{h," in text and "@misc{z," in text
    swapped = text.replace("@article{h,", "@article{TMP,").replace("@misc{z,", "@misc{h,").replace("@article{TMP,", "@article{z,")
    _clear_http_cache()
    s, _notes, _urls = _doi_audit(web, tmp_path, swapped)
    store = _cache_json(s)["store"]
    assert (store["z"]["ids"].get("doi"), store["h"]["ids"].get("doi")) == ("10.1126/science.1094515", _ZENODO.lower()), store


def test_a_datacite_doi_given_on_review_settles_an_entry_whose_title_is_written_otherwise(web, tmp_path):
    other = _ZENODO_BIB.replace(f", doi = {{{_ZENODO}}}", "")
    other = other.replace(bibaudit.parse_bib(other)["entries"][0]["fields"]["title"], "A calcium carbonate fouling simulator")
    first, _notes, _urls = _doi_audit(web, tmp_path, other)
    assert first["queue"], first["status"]
    bibaudit.resolve(tmp_path / "refs.bib", first["queue"][0]["key"], doi=_ZENODO, note="the DOI, by its first author")
    _clear_http_cache()
    s, notes, _urls = _doi_audit(web, tmp_path, (tmp_path / "refs.bib").read_text())
    assert s["status"] == {"verified": 1} and _written(tmp_path)["title"] == "A calcium carbonate fouling simulator", (s["status"], notes)

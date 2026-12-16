META_GREY = "#707070"
"""Annotation grey for text (direction-of-goodness cues, meta lines): 4.95:1 on
white, above the 4.5:1 WCAG 2.x asks of text. Non-focal greys in
`focal_palette` are marks and meet the 3:1 asked of graphics."""

COMPARATOR_GREY = "#8F8F8F"
"""`focal_palette(other='grey')`'s comparator grey: 3.23:1 on white."""

ORDINAL_GREYS = (0.56, 0.30)
"""`focal_palette(other='ordinal')`'s grey ramp, lightest to darkest (sRGB
value): 3.24:1 to 8.5:1 on white. A lone comparator takes 0.55 (3.35:1)."""


def _wcag_contrast(c, bg="#ffffff"):
    """WCAG 2.x contrast ratio of two colours, from sRGB relative luminance."""
    import matplotlib.colors as mcolors

    def lum(col):
        lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in mcolors.to_rgb(col)]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((lum(c), lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _darken_to(c, ratio=3.0):
    """`c` as hex, scaled toward black just enough to reach `ratio` against white
    (hue and saturation kept); unchanged when it already does."""
    import matplotlib.colors as mcolors

    rgb = mcolors.to_rgb(c)
    if _wcag_contrast(rgb) >= ratio:
        return mcolors.to_hex(rgb)
    lo, hi = 0.0, 1.0  # a scale that passes (black), one that fails
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _wcag_contrast(tuple(v * mid for v in rgb)) >= ratio else (lo, mid)
    out = mcolors.to_hex(tuple(v * lo for v in rgb))
    while _wcag_contrast(out) < ratio:  # hex rounding can land a hair short
        out = mcolors.to_hex(tuple(max(0.0, v - 1 / 255) for v in mcolors.to_rgb(out)))
    return out


def apply_figure_style(*, frame="open", font=None, sizes=(8, 7, 6), grid=False):
    """Set matplotlib rcParams for publication-grade output. Call once before plotting.

    This sets mechanics (role-mapped font-size ladder, outward ticks, frameless
    legends, 300-dpi save, Type-42 embedded fonts) — not a house aesthetic.
    Frame, font and the size ladder are parameters.

    frame : 'open' (bottom+left spines, default) | 'boxed' (all four) | 'none'
    font  : sans-serif family name; None = system default sans-serif
    sizes : (base, secondary, tick) — titles/axis-labels, legend/annotation, ticks
    grid  : whether to draw axes.grid (default False)
    """
    import matplotlib as mpl

    if frame not in ("open", "boxed", "none"):
        raise ValueError(f"frame must be 'open'|'boxed'|'none', got {frame!r}")
    # Best-effort: register any locally-installed fonts (e.g. conda mscorefonts in
    # $CONDA_PREFIX/fonts) that sit off matplotlib's default scan path. Silently
    # skipped when the directory is absent or a font fails to load.
    import contextlib

    with contextlib.suppress(Exception):
        import os, sys, glob, matplotlib.font_manager as fm

        fdir = os.path.join(os.environ.get("CONDA_PREFIX") or sys.prefix, "fonts")
        if os.path.isdir(fdir):
            known = {f.fname for f in fm.fontManager.ttflist}
            for f in glob.glob(os.path.join(fdir, "*.ttf")):
                if f not in known:
                    fm.fontManager.addfont(f)
    base, secondary, tick = sizes
    boxed = frame == "boxed"
    rc = {
        "font.family": "sans-serif",
        "font.size": base,
        "axes.labelsize": base,
        "axes.titlesize": base,
        "legend.fontsize": secondary,
        "xtick.labelsize": tick,
        "ytick.labelsize": tick,
        "axes.linewidth": 0.6,
        "xtick.direction": "out",
        "ytick.direction": "out",
        "xtick.major.size": 3,
        "ytick.major.size": 3,
        "xtick.major.width": 0.6,
        "ytick.major.width": 0.6,
        "axes.spines.top": boxed,
        "axes.spines.right": boxed,
        "axes.spines.left": frame != "none",
        "axes.spines.bottom": frame != "none",
        "axes.grid": bool(grid),
        "legend.frameon": False,
        "figure.dpi": 200,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "axes.titleweight": "normal",
        "axes.titlelocation": "left",
        "axes.labelweight": "normal",
        "lines.linewidth": 1.2,
        "patch.linewidth": 0.6,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    }
    if font:
        rc["font.sans-serif"] = [font, "DejaVu Sans"]
    # matplotlib's RcParams.update stub types keys as a Literal union; a plain
    # str-keyed dict is valid at runtime but trips the checker.
    mpl.rcParams.update(rc)  # pyright: ignore[reportCallIssue, reportArgumentType]


def set_frame(ax, style="open"):
    """§3: set spine visibility on an existing axes. style ∈ {'open','boxed','none'}."""
    show = {
        "open": (False, False, True, True),
        "boxed": (True, True, True, True),
        "none": (False, False, False, False),
    }[style]
    for side, vis in zip(("top", "right", "bottom", "left"), show):
        ax.spines[side].set_visible(vis)
        if vis:
            ax.spines[side].set_linewidth(0.6)
    ax.tick_params(direction="out", length=0 if style == "none" else 3, width=0.6)


def panel_letter(ax, letter, dx=-0.18, dy=1.02, case="lower", fontsize=None):
    """§5.7: bold panel letter outside top-left of axes. case ∈ {'lower','upper'}."""
    import matplotlib.pyplot as plt

    if fontsize is None:
        fontsize = plt.rcParams.get("font.size", 8) + 1  # §5.2: bold + one step above base
    s = letter.lower() if case == "lower" else letter.upper()
    ax.text(dx, dy, s, transform=ax.transAxes, fontweight="bold", fontsize=fontsize, va="bottom", ha="left")


def focal_palette(labels, focal, focal_color, other="muted", base_colors=None):
    """§4.2: map labels → colours with the focal series visually dominant.

    other='muted'   — desaturate base_colors (or a default cycle) toward grey,
                      darkened where needed to keep 3:1 on white
    other='grey'    — uniform light grey for all non-focal (`COMPARATOR_GREY`)
    other='ordinal' — non-focal on a single light→dark grey ramp (input order,
                      `ORDINAL_GREYS`)

    Every non-focal colour reaches WCAG 2.x's 3:1 against white, the contrast
    asked of graphical marks; the focal colour is the caller's.
    """
    import matplotlib.colors as mcolors
    import matplotlib.pyplot as plt

    focal_set = {focal} if isinstance(focal, str) else set(focal)
    n = len(labels)
    if not focal_set & set(labels):
        raise ValueError(f"focal {focal!r} not found in labels")
    if base_colors is None:
        base_colors = plt.rcParams["axes.prop_cycle"].by_key().get("color", ["#444444"])
    base_colors = [base_colors[i % len(base_colors)] for i in range(n)]
    if other == "grey":
        rest = [COMPARATOR_GREY] * n
    elif other == "ordinal":
        nf = max(1, n - len(focal_set))
        light, dark = ORDINAL_GREYS
        ramp = [
            mcolors.to_hex((v, v, v))
            for v in ([0.55] if nf == 1 else [light - (light - dark) * i / (nf - 1) for i in range(nf)])
        ]
        rest, k = [], 0
        for l in labels:
            rest.append(ramp[min(k, nf - 1)])
            k += l not in focal_set
    else:  # 'muted'

        def mute(c):
            r, g, b = mcolors.to_rgb(c)
            m = (r + g + b) / 3
            return mcolors.to_hex((0.3 * r + 0.7 * m, 0.3 * g + 0.7 * m, 0.3 * b + 0.7 * m))

        rest = [_darken_to(mute(c), 3.0) for c in base_colors]
    return [focal_color if l in focal_set else rest[i] for i, l in enumerate(labels)]


def _present(y):
    """The values of one group as a flat float array, missing values (NaN) dropped."""
    import numpy as np

    a = np.asarray(y, dtype=float).ravel()
    return a[~np.isnan(a)]


def bar_with_points(
    ax,
    x,
    ymat,
    labels,
    colors,
    jitter=0.08,
    show_points=True,
    errorbar=None,
    point_alpha=0.5,
    point_size=8,
    seed=0,
):
    """§6.1: bar = mean; optionally overlay raw points or draw an interval.

    colors   : per-label colour list (e.g. from focal_palette)
    errorbar : None | 'sd' | 'ci95' — drawn only when show_points is False.
               'ci95' is the t-distribution 95% CI of the mean
               (half-width t_{0.975,n-1} · s/√n); correct at small n where the
               z-approximation (1.96·s/√n) is markedly too narrow.
    seed     : seed of the point jitter, so the same data draws the same figure.

    A NaN is a missing value: it is left out of the mean, the interval (n counts
    the values present) and the points. A group with no value draws no bar —
    mark it (`n.d.`) at its slot, §6.1.
    """
    import numpy as np

    groups = [_present(y) for y in ymat]
    means = np.array([g.mean() if g.size else np.nan for g in groups], float)
    err = None
    if errorbar and not show_points:
        if errorbar == "sd":
            err = np.array([np.std(g, ddof=1) if g.size > 1 else 0 for g in groups])
        elif errorbar == "ci95":
            from scipy.stats import t

            def _hw(g):
                n = g.size
                return t.ppf(0.975, n - 1) * np.std(g, ddof=1) / np.sqrt(n) if n > 1 else 0

            err = np.array([_hw(g) for g in groups])
    ax.bar(x, means, color=colors, width=0.7, edgecolor="none", yerr=err, error_kw={"elinewidth": 0.8, "capsize": 0})
    if show_points:
        rng = np.random.default_rng(seed)
        for xi, ys in zip(x, groups):
            if ys.size > 1:
                jit = rng.uniform(-jitter, jitter, ys.size)
                ax.scatter(
                    np.full(ys.size, xi) + jit,
                    ys,
                    s=point_size,
                    color="black",
                    alpha=point_alpha,
                    zorder=3,
                    linewidths=0,
                )
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    return ax


def strip_with_median(ax, groups, values, colors=None, jitter=0.12, seed=0):
    """§6.1: jittered points + bold horizontal median tick per group.

    A NaN is a missing value, left out of the points and the median; a group
    with no value gets no tick. ``seed`` seeds the jitter, so the same data
    draws the same figure."""
    import numpy as np

    labs = list(groups)
    if colors is None:
        colors = ["#444444"] * len(labs)
    rng = np.random.default_rng(seed)
    for i, (ys, c) in enumerate(zip(values, colors)):
        ys = _present(ys)
        jit = rng.uniform(-jitter, jitter, ys.size)
        ax.scatter(np.full(ys.size, i) + jit, ys, s=10, color=c, alpha=0.6, linewidths=0, zorder=2)
        if ys.size:
            m = np.median(ys)
            ax.plot([i - 0.22, i + 0.22], [m, m], color="black", lw=1.6, zorder=3)
    ax.set_xticks(range(len(labs)))
    ax.set_xticklabels(labs)
    return ax


_LOWER_WORDS = frozenset({"lower", "less", "smaller", "fewer"})
_HIGHER_WORDS = frozenset({"higher", "more", "greater", "larger", "bigger"})



def goodness_arrow(ax, text="higher = better", loc="upper left", axis="y", fontsize=None, better=None):
    """§3.6: small upright direction-of-goodness cue in the margin.

    The arrow points the way better lies: ``better`` is 'higher' or 'lower'.
    None reads it from the text, one clause at a time (clauses end at , ; and
    at a full stop — not a decimal point, not "vs.", not the comma of "the
    lower, the better"): each verdict ("better"/"worse") pairs with the
    nearest direction word ("lower"/"less"/"smaller"/"fewer" or
    "higher"/"more"/"greater"/"larger"/"bigger") BEFORE it in its clause, and
    with the nearest one after it only when none precedes — "the lower the
    better", "lower loss is better", "lower → better", "higher error = worse",
    "error at higher resolution (lower is better)", "fewer errors is better
    than more", "better when lower". A text with no verdict, or no direction
    word, points up as the default does ("faster = better", "worse"). One whose
    direction and verdict pair in no clause, or whose pairs disagree, raises
    ValueError — pass ``better``. Up/down on the y axis, right/left on the x
    axis."""
    import matplotlib.pyplot as plt

    if better is None:
        import re

        named, seen_dir, seen_verdict = set(), False, False
        t = re.sub(r"\bthe (\w+)\s*,\s*the\b", r"the \1 the", text.lower())  # "the lower, the better"
        for clause in re.split(r"[,;]|(?<!\bvs)\.(?!\d)", t):
            words = re.findall(r"[a-z]+", clause)
            dirs = [i for i, w in enumerate(words) if w in _LOWER_WORDS | _HIGHER_WORDS]
            verdicts = [i for i, w in enumerate(words) if w in ("better", "worse")]
            seen_dir, seen_verdict = seen_dir or bool(dirs), seen_verdict or bool(verdicts)
            for v in verdicts if dirs else ():
                before = [i for i in dirs if i < v]
                d = before[-1] if before else dirs[0]  # nearest before it, else nearest after it
                named.add("higher" if (words[d] in _HIGHER_WORDS) == (words[v] == "better") else "lower")
        if len(named) > 1 or (not named and seen_dir and seen_verdict):
            raise ValueError(f"goodness_arrow: cannot tell which way {text!r} points; pass better='higher'|'lower'")
        better = named.pop() if named else "higher"
    if better not in ("higher", "lower"):
        raise ValueError(f"better must be 'higher'|'lower'|None, got {better!r}")
    if fontsize is None:
        fontsize = plt.rcParams["legend.fontsize"]  # secondary / annotation role
    pos = {
        "upper left": (0.02, 0.98),
        "upper right": (0.98, 0.98),
        "lower left": (0.02, 0.02),
        "lower right": (0.98, 0.02),
    }[loc]
    ha = "left" if "left" in loc else "right"
    va = "top" if "upper" in loc else "bottom"
    up = better == "higher"
    arrow = ("↑ " if up else "↓ ") if axis == "y" else ("→ " if up else "← ")
    ax.text(pos[0], pos[1], arrow + text, transform=ax.transAxes, fontsize=fontsize, color=META_GREY, ha=ha, va=va)


def two_tier_label(name, meta):
    """§5: two-line label string (name / metadata). Meta line styled separately by caller."""
    return f"{name}\n{meta}"


def end_of_line_labels(ax, xs, ys, labels, colors=None, dx=0.01, fontsize=None):
    """§6.3 / §7.3: label each line series at its right end instead of a legend box.

    Each label sits at its series' last point with a finite value (a trailing
    NaN is a gap, not an end), stepped right by ``dx`` of the axes width — a
    fixed distance on screen, so a log axis steps the same as a linear one.
    A series with no finite point raises ValueError: its identity label would
    be lost (§2.1)."""
    import matplotlib.pyplot as plt
    import matplotlib.transforms as mtransforms
    import numpy as np

    if fontsize is None:
        fontsize = plt.rcParams["font.size"]  # base / series-identity role
    if colors is None:
        colors = [None] * len(labels)
    fig = ax.figure
    step = mtransforms.ScaledTranslation(dx * ax.get_position().width * fig.get_figwidth(), 0, fig.dpi_scale_trans)
    for x, y, lab, c in zip(xs, ys, labels, colors):
        xa, ya = np.asarray(x), np.asarray(y, dtype=float)
        ok = np.isfinite(ya)
        if xa.dtype.kind in "fiu":
            ok &= np.isfinite(xa.astype(float))
        if not ok.any():
            raise ValueError(f"end_of_line_labels: series {lab!r} has no finite point to label")
        i = np.flatnonzero(ok)[-1]
        ax.text(
            xa[i], ya[i], lab, color=c, va="center", ha="left", fontsize=fontsize, transform=ax.transData + step
        )


def panel_crops(fig, dpi=None, pad_px=6, bbox_inches=None, pad_inches=None):
    """§9.2: pixel-space crop boxes for each lettered panel in the SAVED PNG.

    Returns ``{letter: (x0, y0, x1, y1)}`` in image-space pixels (origin
    top-left, matching PIL's ``Image.crop``). Panels are detected as bold single-character ``Text``
    objects placed by :func:`panel_letter`; each panel's crop is its axes'
    tightbbox mapped into the saved file's pixel space, padded by ``pad_px``.
    For §3.4 composites (abutting subplots sharing an axis, letter on the
    leftmost only) the crop unions in letterless ``sharex``/``sharey`` siblings
    on the same grid row/col so the whole composite is covered. When no axes
    carries a panel letter (standalone plot, or a figure-composer sub-agent),
    falls back to one crop per axes keyed by index.

    ``bbox_inches`` mirrors ``Figure.savefig`` semantics: ``None`` means
    *consult rcParams* (so under :func:`apply_figure_style` it resolves to
    ``'tight'``); pass an explicit ``Bbox`` only if you saved with one. The
    boxes are clamped to the saved image extent regardless.

        >>> from PIL import Image
        >>> fig.savefig("fig.png")  # bbox_inches='tight' via rcParams
        >>> img = Image.open("fig.png")
        >>> for letter, box in panel_crops(fig).items():
        ...     img.crop(box).save(f"panel_{letter}.png")  # Read the crops that need it
    """
    import matplotlib as mpl
    import matplotlib.text
    from matplotlib.transforms import Bbox, BboxBase

    if dpi is None:
        dpi = mpl.rcParams.get("savefig.dpi", fig.dpi)
        if dpi == "figure":
            dpi = fig.dpi
    dpi = float(dpi)
    if bbox_inches is None:
        bbox_inches = mpl.rcParams.get("savefig.bbox")
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    # Saved-image frame in *inches*: origin (ox_in, oy_in), size (W_in, H_in).
    if bbox_inches == "tight":
        if pad_inches is None:
            pad_inches = mpl.rcParams.get("savefig.pad_inches", 0.1)
        tb = fig.get_tightbbox(r).padded(pad_inches)
        ox_in, oy_in = tb.x0, tb.y0
        W_in, H_in = tb.width, tb.height
    elif isinstance(bbox_inches, BboxBase):
        ox_in, oy_in = bbox_inches.x0, bbox_inches.y0
        W_in, H_in = bbox_inches.width, bbox_inches.height
    else:
        ox_in, oy_in = 0.0, 0.0
        W_in, H_in = fig.get_size_inches()
    W_px, H_px = round(W_in * dpi), round(H_in * dpi)
    lettered = {}
    for ax in fig.axes:
        for t in ax.findobj(matplotlib.text.Text):
            s = (t.get_text() or "").strip()
            if len(s) == 1 and s.isalpha() and t.get_fontweight() in ("bold", 700):
                lettered[ax] = s
                break
    # No panel letters (standalone plot, or a figure-composer sub-agent which is
    # told NOT to draw its own letter): fall back to one crop per axes so the
    # §9.2 loop still inspects something instead of silently iterating over {}.
    if not lettered:
        lettered = {ax: str(i) for i, ax in enumerate(fig.axes)}
    out = {}
    for ax, letter in lettered.items():
        bbs = [ax.get_tightbbox(r)]  # display px at fig.dpi
        # §3.4: a composite panel (abutting subplots sharing an axis, letter on
        # the leftmost only) spans its letterless sharex/sharey siblings in the
        # same grid row/col — NOT the whole grid that `subplots(sharey=True)`
        # (== 'all') joins transitively.
        ss = ax.get_subplotspec()
        for sib in fig.axes:
            if sib is ax or sib in lettered:
                continue
            ssib = sib.get_subplotspec()
            same_row = ss is None or ssib is None or ss.rowspan == ssib.rowspan
            same_col = ss is None or ssib is None or ss.colspan == ssib.colspan
            if (ax.get_shared_y_axes().joined(ax, sib) and same_row) or (
                ax.get_shared_x_axes().joined(ax, sib) and same_col
            ):
                bbs.append(sib.get_tightbbox(r))
        bb = Bbox.union(bbs)
        # display-px → inches → saved-frame inches → saved px (y flipped)
        bx0 = (bb.x0 / fig.dpi - ox_in) * dpi
        bx1 = (bb.x1 / fig.dpi - ox_in) * dpi
        by0 = H_px - (bb.y1 / fig.dpi - oy_in) * dpi
        by1 = H_px - (bb.y0 / fig.dpi - oy_in) * dpi
        out[letter] = (
            max(int(bx0) - pad_px, 0),
            max(int(by0) - pad_px, 0),
            min(int(bx1) + pad_px, W_px),
            min(int(by1) + pad_px, H_px),
        )
    return out

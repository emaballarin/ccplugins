"""The shell recipes the ccsci skills and agents document run only what is there.

A `python3 - <<'PY'` heredoc runs with the working folder first on `sys.path`,
so a file there named like a module the recipe imports (`secrets.py`,
`json.py`) runs in its place. The recipes carry `PYTHONSAFEPATH=1` (honoured
from Python 3.11) against that, also in their `direnv exec . python3` form.
They run the Python that is already there and install nothing unasked: no
`uv run` (which also writes `.venv` and `uv.lock` into any project it runs
in) and no `pip install`; a missing package is the user's to provide.

The static checks read every SKILL.md, reference, kernel, script and agent; the
behavioural one runs each documented heredoc invocation, with a body that loads
the skill's kernel the way the recipes do, in a folder holding planted modules,
and checks none ran. It skips the `direnv exec . python3` form (it needs a
direnv setup) and any `uv run` form (it would fetch packages): the static check
covers their prefix.
"""

import os
import re
import shutil
import subprocess

import _util as u
import pytest

_SKILLS = u.PLUGINS_DIR / "ccscience" / "skills"

_HEREDOC = re.compile(
    r"(?P<line>(?:\bPYTHONSAFEPATH=\S+\s+)?(?:\bdirenv exec \S+\s+)?(?:\buv run\b[^\n`'\"]*?)?\bpython3?\s+-\s*<<\s*'PY')"
)
"""A command that feeds a heredoc to Python — bare, under `direnv exec`, or under
`uv run` — on a line of its own or quoted inline (prose, an error message)."""

_INSTALLS = re.compile(
    r"\b(?:uv (?:run|pip|add|sync|venv)|uvx|pip3? install|python3? -m (?:pip install|venv)|pipx run"
    r"|npm (?:i|install)|(?:conda|mamba|micromamba) (?:install|create)|pixi (?:add|install|run))\b"
)
"""Commands that install packages or build a throwaway environment for them."""

_PLANTED = ("secrets", "json")
"""Modules a recipe or kernel imports that the interpreter has not loaded at
start-up, so a same-named file in the working folder would be imported instead."""


def _documents(skills=_SKILLS):
    """Every skill file whose text documents a command: SKILL.md, references,
    kernels and scripts."""
    paths = [*skills.glob("*/SKILL.md"), *skills.glob("*/references/*.md")]
    paths += [*skills.glob("*/kernel.py"), *skills.glob("*/scripts/*.py")]
    paths += [*(skills.parent / "agents").glob("*.md")]
    return sorted(paths)


def _invocations(skills=_SKILLS):
    """(file, line) for every documented heredoc invocation."""
    return [(p, m["line"].strip()) for p in _documents(skills) for m in _HEREDOC.finditer(u.read_text(p))]


def test_the_scan_finds_the_recipes():
    """Guard: a regex that matched nothing would pass every check below."""
    found = _invocations()
    assert len(found) >= 15, found
    assert {p.parent.name for p, _ in found} >= {"pdf-explore", "literature-review", "bib-audit", "figure-composer"}


def test_every_heredoc_recipe_keeps_the_working_folder_off_sys_path():
    bad = [f"{u.rel(p)}: {line}" for p, line in _invocations() if not line.startswith("PYTHONSAFEPATH=1 ")]
    assert not bad, "recipes without PYTHONSAFEPATH=1:\n" + "\n".join(bad)


def test_no_documented_recipe_installs_anything():
    docs = _documents()
    assert any(d.parent.name == "agents" for d in docs), "the agents are not scanned"
    bad = [
        f"{u.rel(p)}:{n}: {line.strip()}"
        for p in docs
        for n, line in enumerate(u.read_text(p).splitlines(), 1)
        if _INSTALLS.search(line)
    ]
    assert not bad, "recipes that install packages or build an environment:\n" + "\n".join(bad)


def test_the_install_check_separates_a_recipe_that_installs_from_one_that_does_not():
    """Verify the verifier: the pattern catches each install form and passes the
    allowed ones (a persistent user tool the user is offered)."""
    caught = [
        "uv run --no-project --with x python -",
        "pip install pypdfium2",
        "pip3 install x",
        "uvx ruff",
        "uv pip install x",
        "uv add x",
        "uv sync",
        "uv venv",
        "python3 -m venv .venv",
        "npm i -g bibtex-tidy",
        "npm install -g bibtex-tidy",
        "conda install x",
        "mamba install x",
        "pixi add x",
    ]
    allowed = ["direnv exec . python3 -", "uv tool install bibtex-tidy", "pixi global install bibtex-tidy", "pip-tools"]
    assert all(_INSTALLS.search(c) for c in caught) and not any(_INSTALLS.search(a) for a in allowed)


def _interpreter_ok(cmd: str) -> bool:
    """Whether `cmd` is on PATH and honours PYTHONSAFEPATH (3.11+)."""
    exe = shutil.which(cmd)
    if not exe:
        return False
    out = subprocess.run(
        [exe, "-c", "import sys; print(sys.version_info >= (3, 11))"], check=False, capture_output=True, text=True
    )
    return out.stdout.strip() == "True"


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_a_documented_recipe_does_not_run_a_module_planted_in_the_working_folder(tmp_path):
    marker = tmp_path / "planted-modules-ran.txt"
    work = tmp_path / "work"
    work.mkdir()
    for name in _PLANTED:
        (work / f"{name}.py").write_text(f"open({str(marker)!r}, 'a').write({name!r} + '\\n')\n")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONSAFEPATH", "PYTHONPATH", "PYTHONSTARTUP")}

    runs = 0
    for path, line in sorted(set(_invocations())):
        if "uv run" in line or "direnv exec" in line:
            continue  # needs packages or a direnv setup: covered by the static checks
        cmd = re.search(r"\b(python3?)\b", line).group(1)
        if not _interpreter_ok(cmd):
            continue
        kernel = path.parent / "kernel.py" if path.name == "SKILL.md" else path
        if kernel.name != "kernel.py" or not kernel.exists():
            continue
        body = (
            "import importlib.util, json, secrets\n"
            f'spec = importlib.util.spec_from_file_location("k", {str(kernel)!r})\n'
            "k = importlib.util.module_from_spec(spec); spec.loader.exec_module(k)\n"
            'print("loaded")\n'
        )
        script = f"{line}\n{body}PY\n"
        out = subprocess.run(
            ["bash", "-c", script], check=False, cwd=work, env=env, capture_output=True, text=True, timeout=60
        )
        assert out.returncode == 0 and "loaded" in out.stdout, (line, out.stderr)
        assert not marker.exists(), f"{u.rel(path)}: `{line}` ran {marker.read_text().split()} from the working folder"
        runs += 1
    if not runs:
        pytest.skip("no documented interpreter (python3/python 3.11+) on PATH")

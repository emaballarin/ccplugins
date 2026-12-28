import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { deletions } from "../lib/scripts.ts";

const cwd = mkdtempSync(join(tmpdir(), "scripts-"));
after(() => rmSync(cwd, { recursive: true, force: true }));
const put = (name: string, text: string) => {
    mkdirSync(join(cwd, name, ".."), { recursive: true });
    writeFileSync(join(cwd, name), text);
};
put("clean.py", "import shutil\n# shutil.rmtree('no')\nshutil.rmtree('out')\n");
put("train.py", "print('remove nothing')\nopts = dict(truncate=True, rm=1)\n");
put("sub/clean.py", "import os\nos.remove('x')\n");
put("pkg/tool/__main__.py", "from pathlib import Path\nPath('a').unlink()\n");
put("all.sh", "#!/bin/bash\necho start\npython3 clean.py\n");
put("wipe.sh", "rm -rf build\n");
put("wipe.mjs", "import { rm } from 'node:fs/promises';\nfs.rmSync('build');\n");
put("tool", "#!/usr/bin/env python3\nimport subprocess\nsubprocess.run(['rm', '-r', 'data'])\n");
chmodSync(join(cwd, "tool"), 0o755);
put("many.py", "os.remove(a)\n".repeat(7));
const seen = (command: string) => deletions(command, cwd);

test("a script that deletes files is found, however it is started, and the line is shown", () => {
    for (const command of [
        "python3 clean.py",
        "python clean.py --all | tee log",
        "FOO=1 nohup ~/x/bin/python -u clean.py &",
        "uv run python clean.py",
        "uv run --no-sync clean.py",
        "timeout 5m python3 -X dev clean.py",
        "ls; python3 'clean.py'",
        `python3 ${cwd}/clean.py`,
        "python3 $PWD/clean.py",
        "python3 \\\n  clean.py",
        "for i in 1 2; do python3 clean.py; done",
        "torchrun --nproc_per_node 2 clean.py",
        "$(python3 clean.py)",
    ])
        assert.equal(seen(command), "clean.py:3 shutil.rmtree('out')", command);
    assert.equal(seen("cd sub && python3 clean.py"), "sub/clean.py:2 os.remove('x')");
    assert.equal(seen("python3 -m pkg.tool --now"), "pkg/tool/__main__.py:2 Path('a').unlink()");
    assert.equal(seen("bash wipe.sh"), "wipe.sh:1 rm -rf build");
    assert.equal(seen("source ./wipe.sh"), "wipe.sh:1 rm -rf build");
    assert.equal(seen("node wipe.mjs"), "wipe.mjs:2 fs.rmSync('build');");
    assert.equal(seen("./tool"), "tool:3 subprocess.run(['rm', '-r', 'data'])");
    assert.equal(seen("bash all.sh"), "clean.py:3 shutil.rmtree('out')", "through a shell script");
    assert.equal(
        seen("python3 many.py"),
        "many.py:1 os.remove(a); many.py:2 os.remove(a); many.py:3 os.remove(a); many.py:4 os.remove(a); many.py:5 os.remove(a); and 2 more"
    );
});

test("options, runners and folders do not hide the script", () => {
    const line = "clean.py:3 shutil.rmtree('out')";
    for (const command of [
        "python3 clean.py -m lr=1,2",
        "python3 clean.py -m resnet50",
        "python3 -m torch.distributed.run --nproc_per_node 2 clean.py",
        "python3 -m pdb clean.py",
        "python3 <clean.py",
        "ipython clean.py",
        "bash -lc 'python3 clean.py'",
        "bash -c 'cd sub && ls'; python3 clean.py",
        "(cd sub/none && ls); python3 clean.py",
        'cd "$HERE" && python3 clean.py',
    ])
        assert.equal(seen(command), line, command);
    for (const command of ["nohup ./tool &", "time ./tool", "timeout 5m ./tool", "env A=1 ./tool", "A=1 ./tool"])
        assert.match(seen(command) ?? "", /^tool:3 /, command);
    put("sub/run.sh", 'cd "$(dirname "$0")"\npython3 clean.py\n');
    assert.equal(seen("bash sub/run.sh"), "sub/clean.py:2 os.remove('x')", "a script that goes to its own folder");
    put("rm.mjs", "import { rm } from 'node:fs/promises';\nconst { rmSync } = require('fs');\nawait rm('out');\n");
    assert.equal(seen("node rm.mjs"), "rm.mjs:3 await rm('out');", "not the lines that bring it in");
    put("a.jl", 'rm("out", recursive=true)\n');
    put("a.R", 'file.remove("out")\n');
    assert.ok(seen("julia a.jl") && seen("Rscript a.R"));
});

test("what stands before the script, where it is started and what runs it are taken into account", () => {
    put("cfg.yaml", "a: 1\n");
    for (const command of [
        "accelerate launch --config_file cfg.yaml clean.py",
        "torchrun --log_dir cfg.yaml clean.py",
        "python3 clean.py>log",
        "python3 clean.py 2>&1 | tail",
    ])
        assert.equal(seen(command), "clean.py:3 shutil.rmtree('out')", command);
    put("sub/child.sh", "python3 clean.py\n");
    assert.equal(
        seen("cd sub && bash child.sh"),
        "sub/clean.py:2 os.remove('x')",
        "a script starts others from the folder it was started in"
    );
    put("wipe", "rm -rf build\n");
    for (const command of ["bash wipe", "source wipe", ". wipe", "./wipe"])
        assert.equal(seen(command), "wipe:1 rm -rf build", "no ending and no first line that names the shell");
    put("tidy.sh", "find out -name '*.tmp' \\\n  -delete\ncase $1 in\n*) rm -r build ;;\nesac\n");
    assert.equal(
        seen("bash tidy.sh"),
        "tidy.sh:2 -delete; tidy.sh:4 *) rm -r build ;;",
        "a command over two lines, and one behind a pattern"
    );
    put("sys.py", "os.system('rm *.tmp')\n");
    assert.equal(seen("python3 sys.py"), "sys.py:1 os.system('rm *.tmp')");
});

test("behind a wrapper, only the program itself counts, not the files it is given", () => {
    put("tests/test_x.py", "subprocess.run('rm -rf build', shell=True)\n");
    put("docs/notes.md", "run `rm -rf build`\n");
    for (const command of [
        "timeout 600 pytest tests/test_x.py",
        "timeout 60 python -m pytest tests/test_x.py",
        "timeout 60 cat docs/notes.md",
        "env A=1 ruff check tests/test_x.py",
        "nohup grep -n rm docs/notes.md &",
        "time -p pytest tests/test_x.py",
        "env -i cat docs/notes.md",
        "mywrap ./tool",
    ])
        assert.equal(seen(command), undefined, command);
    for (const command of [
        "timeout -k 5 1.5h ./tool",
        "nice -n 10 ./tool",
        "nohup env A=1 ./tool",
        "timeout -s KILL 60 ./tool",
        "timeout $LIMIT ./tool",
        'timeout "$LIMIT" ./tool',
        "timeout ${T}s ./tool",
        "env -u PYTHONPATH ./tool",
        'env A="x y" ./tool',
        'A="x y" ./tool',
        "stdbuf -o L ./tool",
        "time -o log.txt ./tool",
        "exec -a job ./tool",
        "direnv exec sub ./tool",
        "direnv exec . ./tool",
    ])
        assert.match(seen(command) ?? "", /^tool:3 /, command);
    for (const command of ["mywrap -m 8GB ./tool", "mywrap --tag nightly ./tool"])
        assert.match(deletions(command, cwd, cwd, ["mywrap"]) ?? "", /^tool:3 /, "a wrapper named in the settings");
});

test("the value of a secret is not repeated", () => {
    put("key.sh", "API_TOKEN=abc123\ncurl -H $API_TOKEN x; rm out\n");
    assert.equal(seen("bash key.sh"), "key.sh:2 curl -H $API_TOKEN x; rm out [API_TOKEN=…]");
});

put("only.py", "from shutil import rmtree\nimport os.remove\n");
test("nothing is said of a script that deletes nothing, nor of one that is not started", () => {
    for (const command of [
        "python3 train.py",
        "python3 train.py --out clean",
        "wc -l clean.py",
        "ruff check clean.py",
        "python3 -c 'print(1)'",
        `python3 -c '${"x".repeat(9000)}'`,
        "python3 missing.py",
        "python3",
        "python3 -m pytest sub/clean.py",
        "uv run ruff check clean.py",
        "python3 -m py_compile clean.py",
        "python3 only.py",
        "ruff check . clean.py",
        "# python3 clean.py",
        "python3 -c pass clean.py",
        "node -e 1 wipe.mjs",
        "bash -c 'echo hi'",
        "",
    ])
        assert.equal(seen(command), undefined, command);
});

test("scripts that start each other are read once each", () => {
    put("a.sh", "bash b.sh\n");
    put("b.sh", "bash a.sh\nrm x\n");
    assert.equal(seen("bash a.sh"), "b.sh:2 rm x");
});

test("the reviewer is told where a deleted name gets its value", () => {
    put("tmp.sh", "tmp=$(mktemp -d)\ntrap 'rm -rf \"$tmp\"' EXIT\n");
    assert.equal(seen("bash tmp.sh"), "tmp.sh:2 trap 'rm -rf \"$tmp\"' EXIT [tmp=$(mktemp -d)]");
    put("two.py", "out = 'a'\nout: str = args.out\nif out == 'b': pass\nout = 'c'\nshutil.rmtree(out)\n");
    assert.equal(seen("python3 two.py"), "two.py:5 shutil.rmtree(out) [out='a' or args.out or others]");
});

test("a huge script takes no noticeable time", () => {
    put("huge.sh", "tmp=1\nrm $tmp\npython3 many.py x\n".repeat(30_000));
    const start = process.cpuUsage();
    assert.match(seen("bash huge.sh") ?? "", /and \d+ more$/);
    assert.ok(process.cpuUsage(start).user < 3e6);
});

test("a long line is cut around the deletion, and the cut is marked", () => {
    put("long.py", `${"x = 1; ".repeat(30)}shutil.rmtree('build/tmp')${"; y = 2".repeat(30)}\n`);
    const said = seen("python3 long.py") ?? "";
    assert.match(said, /^long\.py:1 ….*shutil\.rmtree\('build\/tmp'\).*…$/);
    assert.ok(said.length < 125);
});

test("only scripts of the project and of the temporary folder are looked into", () => {
    const tool = join(import.meta.dirname, "../../check.sh");
    if (!tool.startsWith(tmpdir())) assert.equal(deletions(`bash ${tool}`, cwd), undefined); // this repository may lie there
    assert.ok(deletions(`bash ${tool}`, cwd, join(import.meta.dirname, "../..")));
});

test("what a program is given beside the code that it reads is data", () => {
    const E = "<<'E'\nprint(1)\nE";
    for (const command of [
        `python3 - clean.py ${E}`,
        `python3 -u - "$X" clean.py ${E}`,
        `uv run - clean.py ${E}`,
        "python3 - clean.py < train.py",
        "cat train.py | python3 - clean.py",
        "bash -s wipe.sh <<'E'\nls\nE",
        "python3 -c 'print(1)' clean.py",
        "python3 -m json.tool clean.py",
        'cat clean.py | bash -c "wc -l"',
        "cat clean.py | python3 count.py",
        'cat clean.py | python3 "$TOOL"',
        "cat clean.py | perl -lane 'print'",
        "cat clean.py | wc -l",
    ])
        assert.equal(seen(command), undefined, command);
    put("wipe", "rm -r old\n");
    put("tools/clean", "import shutil\nshutil.rmtree('old')\n");
    for (const command of [
        "bash wipe -m release",
        "bash -x wipe -m 5",
        "python3 tools/clean -m 5",
        "python3 -m cProfile tools/clean",
        "python3 clean.py - x",
        "uv run --with sh -s clean.py",
        "bash -cs './wipe.sh'",
        "bash --rcfile -s wipe.sh",
        "perl -I - clean.py",
        "node -r - clean.py",
        "python3 -W - clean.py",
        "python3 -X - clean.py",
        'cat "clean.py" | python3',
        "python3 clean.py -s 3 -",
        "uv run bash - wipe.sh",
        "eval 'cat cfg.yaml | python3 clean.py'",
        "watch 'cat cfg.yaml | bash wipe.sh'",
        "python3 train.py --class cat cfg.yaml | python3 clean.py",
        "cat clean.py | env A=1 python3 - x",
        "cat clean.py | uv run python -u -",
        "python3 - x < clean.py",
        "cat clean.py | python3 - x",
        "cat clean.py | python3",
        "cat wipe.sh | bash -s x",
        "bash - wipe.sh",
        "bash -- wipe.sh",
        "python3 -m torch.distributed.run --nproc_per_node 1 clean.py",
    ])
        assert.ok(seen(command), command);
});

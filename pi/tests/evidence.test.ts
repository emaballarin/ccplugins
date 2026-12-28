import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, before, beforeEach, test as run } from "node:test";
import { arrival, endTurn, forgetArrivals, noteEnd, noteStart, noteWritten } from "../lib/arrivals.ts";
import { evidence, mask, rootParts } from "../lib/evidence.ts";
import { heldByGit } from "../lib/git-index.ts";
import { readAtMost } from "../lib/read-at-most.ts";
import { runsOf, shellParser } from "../lib/shell-tree.ts";

// Every command here is only read, never run.
const agent = process.env.PI_CODING_AGENT_DIR ?? join(homedir(), ".pi/agent");
const installed = existsSync(join(agent, "npm/node_modules/@gotgenes/pi-permission-system"));
const test = (name: string, body: () => void | Promise<void>) =>
    run(name, { skip: installed ? false : "the permission system, whose parser is used, is not installed" }, body);

let root = "";
let since = 0;
const put = (name: string, text = "x\n"): string => {
    const path = join(root, name);
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, text);
    return path;
};
const git = (...args: string[]) =>
    execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", ...args], {
        cwd: root,
    });
const pause = () => new Promise((resolve) => setTimeout(resolve, 30));
/** Enough on a busy machine; only the tests about time keep the limit that is in use. */
const patience = 20_000;
const facts = async (command: string, more: { patience?: number } = { patience }) =>
    evidence(await runsOf(command, root, ["mywrap"]), { cwd: root, root, since, wrappers: ["mywrap"], ...more });
const about = async (command: string, start: string) => (await facts(command)).find((f) => f.startsWith(start));
const begin = async (id: string, command: string) => noteStart(id, "s", command, (await runsOf(command, root)).runs);

before(async () => {
    if (installed) await shellParser(agent);
    root = mkdtempSync(join(tmpdir(), "evidence-"));
    git("init", "-q");
    put("kept.txt");
    git("add", "kept.txt");
    git("commit", "-qm", "x");
    put("results/a.csv");
    put("results/b.csv");
    put("big/a.csv");
    put("notes.md");
    put("outputs/run1/model.pt");
    put("checkpoints/step1.pt");
    put("node_modules/.bin/tsc");
    put(
        "train.py",
        'from pathlib import Path\nckpt = Path("checkpoints")\nfor step in range(9):\n    save(ckpt / f"step{step}.pt")\n    for old in sorted(ckpt.glob("step*.pt"))[:-3]:\n        old.unlink()\n'
    );
    put("fresh.py", 'import shutil\nout = "outputs/run1"\nshutil.rmtree(out)\n');
    put("report.py", 'import shutil\nAPI_TOKEN = "abc123"\nprint("loss")\nshutil.rmtree("checkpoints")\n');
    put("setup.sh", "echo start\nsudo pacman -S foo\n");
    put("hint.py", 'print("sudo is needed for this")\n');
    await pause();
    since = Date.now();
    await pause();
    put("made.txt");
    put("new/a.csv");
});
after(() => rmSync(root, { recursive: true }));
beforeEach(forgetArrivals);

const LOST = "deletes or replaces what is older than this session and not safe in git";

test("a deletion of something older than the session that git does not hold is named", async () => {
    for (const [command, what] of [
        ["rm -r results", "results (2 files)"],
        ["cd results && rm a.csv", "results/a.csv"],
        ["rm results/*.csv made.txt", "results/a.csv, results/b.csv"],
        ["find results -name 'a*' -delete", "1 file in results"],
        ["find results -mtime +1 -exec rm {} +", "up to 2 files in results"],
        [": > results/a.csv", "results/a.csv"],
        ["> results/a.csv", "results/a.csv"],
        ["mv made.txt results/a.csv", "results/a.csv"],
        ["nohup rm -r results &", "results (2 files)"],
        ["for f in 1; do rm -r results; done", "results (2 files)"],
        ["bash -c 'rm -r results'", "results (2 files)"],
        ["bash <<E\nrm -r results\nE", "results (2 files)"],
        ["(cd big && ls); rm -r results", "results (2 files)"],
        ["mywrap -m 8G rm -r results", "results (2 files)"],
        ["\\rm -r $PWD/results", "results (2 files)"],
    ] as const)
        assert.equal(await about(command, LOST), `${LOST}: ${what}`, command);
});

test("nothing is said to be lost that is not", async () => {
    for (const command of [
        "rm made.txt",
        "rm -r new",
        "rm kept.txt",
        "rm nothing-here",
        "rm -r node_modules",
        "cat results/a.csv",
        "python3 x.py > results/a.csv",
        "> /dev/null",
        `rm ${"x".repeat(5000)}`,
        "rm results/a.csv/x",
        "echo 'rm -r results'",
        "git commit -m 'x\nrm -r results'",
        "cat > n.md <<E\nrm -r results\nE",
        "bash build.sh && cat > n.md <<'E'\nrm -r results\nE",
        "ssh host rm -r results",
        "ssh host 'cd x; rm -r results'",
        "ssh host bash <<E\nrm -r results\nE",
        "docker exec c bash -c 'rm -r results'",
        "ls # rm -r results",
        `python3 -c "print('results')"`,
        `python3 x.py | grep -e "shutil.rmtree('results')"`,
        // `shred` stands for `rm` where a variable decides what goes: its known part alone is no path.
        'shred "$OUT"/*',
        'shred "$DIR"/results',
        'shred results/"$X"',
        'cd "$X" && rm -r results',
        "cd $(mktemp -d) && rm -r results",
        "find . -name '*.pyc' -delete",
        "find . -name __pycache__ -exec rm -r {} +",
        "rm made.txt >> notes.md",
        "rm made.txt < notes.md",
        "mv -n made.txt results/a.csv",
        "mv -t big notes.md",
        "rmdir results",
        "rm -r {results,big}",
    ])
        assert.equal(await about(command, LOST), undefined, command);
});

test("a changed file that git holds is lost all the same", async () => {
    put("kept.txt", "changed\n");
    assert.match((await about("rm kept.txt", LOST)) ?? "", /kept\.txt/);
    git("checkout", "-q", "--", "kept.txt");
    assert.equal(await about("rm kept.txt", LOST), undefined);
});

test("looking runs nothing that a repository names", async () => {
    const mark = join(root, "ran");
    put("pkg/x.txt");
    const inside = (...args: string[]) => execFileSync("git", args, { cwd: join(root, "pkg"), stdio: "ignore" });
    inside("init", "-q");
    inside("config", "filter.f.clean", `touch ${mark}; cat`);
    writeFileSync(join(root, "pkg/.git/hooks/post-index-change"), `#!/bin/sh\ntouch ${mark}\n`, { mode: 0o755 });
    writeFileSync(join(root, "pkg/.gitattributes"), "* filter=f\n");
    inside("-c", "filter.f.clean=cat", "add", "x.txt");
    rmSync(mark, { force: true });
    put("pkg/x.txt", "changed\n");
    await facts("rm pkg/x.txt; rm -r pkg");
    assert.equal(existsSync(mark), false);
    rmSync(join(root, "pkg"), { recursive: true });
});

test("a script that deletes files is shown with the code around, and with what is old among what it names", async () => {
    const says = "runs, outside the sandbox, a script that deletes files";
    const names = "names in its code, near a deletion, what is older than this session and not safe in git";
    assert.match(
        (await about("python3 train.py", says)) ?? "",
        /train\.py:2-6 .*for old in sorted\(ckpt\.glob\("step\*\.pt"\)\)\[:-3\]: ⏎ old\.unlink\(\)/
    );
    assert.equal(await about("python3 train.py", names), `${names}: checkpoints (1 file)`);
    assert.equal(await about("python3 fresh.py", names), `${names}: outputs/run1 (1 file)`);
    assert.equal(
        await about(`python3 -c "import shutil; shutil.rmtree('results')"`, names),
        `${names}: results (2 files)`
    );
    assert.equal(
        await about("python3 - <<'E'\nimport shutil\nout = 'results'\nshutil.rmtree(out)\nE", names),
        `${names}: results (2 files)`
    );
    assert.match(
        (await about("direnv exec . python3 report.py", says)) ?? "",
        /print\("loss"\) ⏎ shutil\.rmtree\("checkpoints"\)/
    );
    assert.doesNotMatch((await facts("python3 report.py")).join(), /abc123/, "credentials are not repeated");
    for (const command of ["cat report.py", "ssh host python3 report.py", "pytest report.py"])
        assert.deepEqual(await facts(command), [], command);
});

const CAME = "runs what arrived from outside in this session";
test("what a download brought is known when it runs, and nothing else is", async () => {
    await pause();
    await begin("a", "git clone https://example.org/kit");
    await pause();
    put("kit/setup.py");
    put("kit/tools/run.sh");
    await pause();
    noteEnd("a", false);
    await pause();
    put("later.py");
    for (const command of [
        "python3 kit/setup.py",
        "cd kit && make",
        "cd kit/tools && ./run.sh",
        "bash kit/tools/run.sh",
        "pip install -e kit/",
        "pip install ./kit",
        "cd kit && python3 -c 'print(1)'",
    ])
        assert.equal(await about(command, CAME), `${CAME}: kit (git clone https://example.org/kit)`, command);
    for (const command of [
        "python3 later.py",
        "ls kit",
        "cat kit/setup.py",
        "cd kit && git log",
        "python3 train.py --data kit/data.csv",
    ])
        assert.equal(await about(command, CAME), undefined, command);
});

test("a file that a download wrote counts, a folder that it only used does not", async () => {
    put("old.sh");
    await pause();
    await begin(
        "a",
        "mkdir -p work/data && curl -o work/data/x.sh https://example.org/x.sh -o old.sh https://example.org/y"
    );
    await pause();
    put("work/data/x.sh");
    put("old.sh", "new\n");
    await pause();
    noteEnd("a", false);
    await pause();
    put("work/train.py");
    assert.match((await about("bash work/data/x.sh", CAME)) ?? "", /work\/data\/x\.sh/);
    assert.match((await about("bash old.sh", CAME)) ?? "", /old\.sh/, "written over");
    assert.equal(await about("cd work && python3 train.py", CAME), undefined);
});

test("what is no download, or was refused, leaves later work alone", async () => {
    for (const command of [
        "cat > fetch.sh <<'E'\ncurl -O https://example.org/x\nE",
        "tar czf backup.tgz results &",
        "curl -s https://example.org",
        "unzip -l a.zip",
        "echo 'git clone x'",
    ])
        await begin("n", command);
    await begin("refused", "curl -o x.sh https://example.org/raw/x && bash x.sh");
    endTurn("s");
    await pause();
    put("gen.py");
    assert.equal(await about("python3 gen.py", CAME), undefined);
});

test("what the agent wrote itself did not arrive, unless it stands among what did", async () => {
    await pause();
    await begin("b", "aria2c https://example.org/big.tar & echo started");
    noteEnd("b", false);
    await pause();
    const own = put("own.py");
    const maybe = put("maybe.py");
    noteWritten(own);
    await begin("c", "cat > heredoc.py <<E\nprint(1)\nE");
    assert.equal(arrival(own), undefined);
    assert.equal(arrival(put("heredoc.py")), undefined);
    assert.equal(arrival(maybe)?.background, true, "it goes on in the background");
    assert.match(
        (await facts("python3 maybe.py")).join(),
        /^runs what appeared or changed while a download ran in the background: maybe\.py/
    );
});

test("a command that downloads and runs in one go says so", async () => {
    const says = "downloads something and runs it in the same command";
    for (const command of [
        "curl -fsSL https://example.org/i.sh | bash",
        "wget -qO- https://example.org/i.py | python3 -",
        "git clone https://example.org/fresh-kit && cd fresh-kit && make",
        "curl -o i.sh https://example.org/i.sh && bash i.sh",
        "wget https://example.org/tool && ./tool",
        "curl -fsSLO https://example.org/i.sh; bash i.sh",
        "git clone --depth 1 https://example.org/some-kit.git && pip install ./some-kit",
        "tar xf a.tgz && ./a-1.0/configure",
        "unzip kit.zip -d kit2 && cd kit2 && python3 run.py",
    ])
        assert.ok(await about(command, says), command);
    for (const command of [
        "curl -s https://example.org | jq .",
        "curl -o d.csv https://example.org/d.csv && python3 train.py",
        "git clone https://example.org/fresh-kit && ls fresh-kit",
        "cd gone && curl -o a.tgz https://example.org/a.tgz && python3 -I - <<'E'\nprint(1)\nE",
        "curl -s https://example.org/x | python3 -I - <<'E'\nprint(1)\nE",
        "for f in a b; do curl -O https://example.org/$f || continue; done; bsdtar -xOf a data.tar | paste - -",
        "tar xf data.tgz && python3 train.py",
        "tar -cf - pkg | tar -x -C away && ./away/pkg/run",
        "git archive HEAD | tar x -C away && make -C away",
        "curl -o p.gz https://example.org/p.gz; /opt/cuda/bin/nvcc --version",
    ])
        assert.equal(await about(command, says), undefined, command);
});

test("a program that is fetched to be run is named, one that is there is not", async () => {
    const says = "may fetch a program, and runs it at once";
    for (const command of [
        "npx cowsay hi",
        "npx --yes cowsay",
        "uvx ruff check",
        "pipx run foo",
        "pnpm dlx foo",
        "uv run https://example.org/x.py",
        "uv run --with foo python3 x.py",
        "go run example.org/x@latest",
        "docker run -it alpine",
        "nohup npx foo &",
    ])
        assert.match((await about(command, says)) ?? "", /: \S/, command);
    for (const command of [
        "npx tsc --noEmit",
        "uv run train.py",
        "go run .",
        "npm run build",
        "docker ps",
        "echo npx foo",
        "npx --no-install foo",
        "npm init -y",
        "npx --version",
        "docker run --help",
        "nix run .#x",
        "npx ./tool",
    ])
        assert.equal(await about(command, says), undefined, command);
});

test("a script that uses sudo is shown at the right place, one that speaks of it is not", async () => {
    assert.match((await facts("bash setup.sh")).join(), /may ask for root rights: setup\.sh:2 sudo pacman/);
    put("long.sh", `${"echo a; ".repeat(30)}sudo pacman -Syu\n`);
    assert.match((await facts("bash long.sh")).join(), /sudo pacman/);
    assert.equal((await facts("python3 hint.py")).length, 0);
});

test("root rights are found behind other programs, and not in mere text or elsewhere", async () => {
    for (const command of [
        "sudo ls",
        "/usr/bin/sudo -n true",
        "env X=1 sudo ls",
        "/usr/bin/env sudo ls",
        "nohup sudo ls &",
        "echo a | sudo tee x",
        "ls; sudo ls",
        "find . -exec sudo ls {} +",
        "ls | xargs -n 1 sudo ls",
        "bash -c 'ls; sudo ls'",
        'sh -lc "sudo ls"',
        "bash -euo pipefail -c 'sudo ls'",
        "bash <<E\nsudo ls\nE",
        "if true; then sudo ls; fi",
        "doas ls",
        "pkexec ls",
        "su - root -c ls",
        "timeout -k 1 5 sudo ls",
        "time -p sudo ls",
        "(sudo ls)",
        "eval sudo ls",
        'eval "sudo ls"',
        "\\sudo ls",
        "watch 'sudo ls'",
        'echo "$(env sudo id)"',
        "ionice -c3 sudo ls",
        "flock l sudo ls",
        "flock l -c 'sudo ls'",
        "X=1 sudo ls",
        "mywrap -m 8G sudo ls",
    ])
        assert.equal(rootParts((await runsOf(command, "/", ["mywrap"])).runs).length, 1, command);
    for (const command of [
        "echo sudo ls",
        "grep -rn sudo .",
        "which sudo",
        "which xargs sudo",
        "man su",
        "man watch su",
        "git commit -m 'no more\nsudo ls'",
        'echo "run:\nsudo pacman -S x"',
        "cat > n.md <<'E'\nsudo pacman -S x\nE",
        "bash build.sh && cat > n.md <<'E'\nsudo pacman -S x\nE",
        "python3 -c 'su = 1'",
        "su=1; echo",
        "find . -name su",
        "ls # sudo ls",
        "rg 'sudo|doas' docs",
        "ssh host sudo ls",
        "ssh box bash -s <<'E'\nsudo ls\nE",
        "docker exec c bash -c 'sudo ls'",
        "fish -n -c 'sudo ls'",
    ])
        assert.deepEqual(rootParts((await runsOf(command, "/")).runs), [], command);
    assert.deepEqual(
        rootParts((await runsOf("env sudo -n true", "/")).runs),
        ["sudo -n true"],
        "as a rule would see it"
    );
});

test("what looks like a credential is left out, and the rest is not", () => {
    for (const text of [
        'login(token="abc123def")',
        'headers = {"Authorization": "Bearer abc123def456"}',
        'os.environ["HF_TOKEN"] = "abc123def"',
        'self.password = "abc123def"',
        "postgres://me:abc123def@host/db",
        'curl -H "Authorization: token abc123def4"',
        "echo abc123def | sudo -S ls",
        "curl -u me:abc123def https://x",
        `x = "${"abc123def".repeat(4)}"`,
    ])
        assert.doesNotMatch(mask(text), /abc123def/, text);
    for (const text of [
        'for old in sorted(ckpt.glob("step*.pt"))[:-3]:',
        'out = Path("outputs/run-2026-12-27-baseline-lr3e-4")',
        "git clone https://example.org/some/repo",
        "tokenizer = load(name)",
        "max_tokens=512",
        'save(ckpt / f"step{step}.pt")',
    ])
        assert.equal(mask(text), text);
});

test("looking takes no time that anybody notices, whatever it is given", async () => {
    const lines = Array.from({ length: 2000 }, (_, i) => `x${i} = "a${i}"\nos.remove(x${i})`).join("\n");
    put("many.py", lines);
    for (const command of [
        Array.from({ length: 1000 }, () => `python3 plot.py --name 'x y' "z"`).join("\n"),
        `cat > g.py <<\\EOF\n${lines}\nEOF`,
        "python3 many.py",
        `rm ${Array.from({ length: 600 }, (_, i) => `f${i}`).join(" ")}`,
        "cd /usr && unlink **/*.nothing",
        "trash /usr",
        `cd /usr && unlink ${Array.from({ length: 300 }, (_, i) => `*/*/*${i}`).join(" ")}`,
        "cd /usr && unlink */*/*/*/*/*.nothing",
    ]) {
        const start = performance.now();
        await facts(command, {});
        const took = Math.round(performance.now() - start);
        assert.ok(took < 1500, `${command.slice(0, 40)}: ${took} ms`);
    }
});

test("asking where a program is runs nothing", async () => {
    for (const command of [
        "command -v sudo",
        "command -v sudo >/dev/null && echo yes",
        "if command -v sudo >/dev/null 2>&1; then echo yes; fi",
        "command -V doas",
        "command -v npx tsc",
        "type sudo",
    ]) {
        assert.deepEqual(rootParts((await runsOf(command, root)).runs), [], command);
        assert.deepEqual(await facts(command), [], command);
    }
    for (const command of ["command sudo ls", "mywrap -- sudo ls", "mywrap --mem 8G -- sudo ls", "uv run sudo ls"])
        assert.equal(rootParts((await runsOf(command, root, ["mywrap"])).runs).length, 1, command);
});

test("data that a program is given is not code that it runs", async () => {
    await pause();
    await begin("a", "tar xf cifar.tar -C data/cifar");
    await pause();
    put("data/cifar/a.bin");
    put("data/cifar/run.py");
    await pause();
    noteEnd("a", false);
    put("fit.py");
    for (const command of [
        "python3 fit.py --data data/cifar",
        "uv run fit.py --data data/cifar",
        "uv run python3 fit.py data/cifar",
        "torchrun --nproc_per_node 1 fit.py --data data/cifar",
        "pytest --data data/cifar",
        "python3 -m json.tool data/cifar/a.bin",
        "cd data/cifar && pdftotext a.bin",
        "wget -O w.pt https://example.org/w.pt && python3 fit.py --weights w.pt",
        "curl -o data.csv https://example.org/data.csv && python3 fit.py data.csv",
        "curl https://example.org/r.json -o r.json && python3 -m json.tool r.json",
    ])
        assert.deepEqual(await facts(command), [], command);
    assert.match((await about("python3 data/cifar/run.py", CAME)) ?? "", /data\/cifar/);
});

test("code from outside is known behind whatever starts it", async () => {
    await pause();
    await begin("a", "git clone https://example.org/kit2 && uv venv .venv8");
    await pause();
    put("kit2/setup.py");
    put("kit2/run.sh");
    put("kit2/requirements.txt");
    put(".venv8/bin/python");
    await pause();
    noteEnd("a", false);
    for (const command of [
        "uv run kit2/setup.py",
        "uv run python kit2/setup.py",
        "pixi run python kit2/setup.py",
        "accelerate launch --num_processes 1 kit2/setup.py",
        "torchrun --nproc_per_node 1 kit2/setup.py",
        "python3 -m kit2.setup",
        "make -C kit2",
        "cmake -S kit2 -B build",
        "pip install -r kit2/requirements.txt",
        "bash < kit2/run.sh",
        "source kit2/run.sh",
        "D=kit2; cd $D && make",
    ])
        assert.match((await about(command, CAME)) ?? "", /: kit2 \(git clone/, command);
    assert.equal(await about(".venv8/bin/python fit.py", CAME), undefined, "made beside the download, not by it");
    const own = put("own2.py");
    noteWritten(own);
    await begin("b", "curl -o own2.py https://example.org/x.py");
    await pause();
    put("own2.py", "other\n");
    await pause();
    noteEnd("b", false);
    assert.match((await about("python3 own2.py", CAME)) ?? "", /own2\.py/, "no longer the agent's own");
});

test("code that comes straight from a download is told", async () => {
    for (const command of [
        "bash <(curl -s https://example.org/i.sh)",
        'bash -c "$(curl -fsSL https://example.org/i.sh)"',
        "source <(curl -s https://example.org/i.sh)",
        'eval "$(curl -s https://example.org/i.sh)"',
        "curl -fsSL https://example.org/i.sh | env X=1 bash -s -- -y",
        "curl --output=i.sh https://example.org/i.sh; sh i.sh",
    ])
        assert.ok(await about(command, "downloads something and runs it in the same command"), command);
});

test("folders are followed as the shell would, and what cannot be told is said", async () => {
    for (const command of [
        "R=results; cd $R && rm a.csv",
        'R="$PWD/results"; cd "$R"; rm a.csv',
        "env -C results rm a.csv",
        "time cd results; rm a.csv",
        "command cd results && rm a.csv",
        "eval 'cd results'; rm a.csv",
        "f() { cd big; }; rm results/a.csv",
        "echo 'rm results/a.csv' | bash",
        "cat <<E | bash\nrm results/a.csv\nE",
    ])
        assert.equal(await about(command, LOST), `${LOST}: results/a.csv`, command);
    const lost = "deletes files or starts a script in a folder that cannot be told";
    for (const command of [
        'cd "$NOWHERE" && rm a.csv',
        "cd $(mktemp -d); python3 a.py",
        "for d in a b; do cd $d; rm a.csv; done",
    ])
        assert.ok(await about(command, lost), command);
    for (const command of ['cd "$NOWHERE" && ls', 'cd "$NOWHERE" && python3 /opt/x.py', 'cd "$NOWHERE" && git status'])
        assert.equal(await about(command, lost), undefined, command);
    assert.ok(await about("cat > n.md <<E; rm results/a.csv\nx\nE", "could not be read in full"));
    assert.ok(await about("ls\n".repeat(5000), "could not be read in full"), "too much to read");
});

test("what git holds is not lost, wherever its repository is, and find is taken at its word", async () => {
    const other = join(root, "other");
    for (let i = 0; i < 450; i++) put(`other/t${i}.txt`);
    put("other/sub/t.txt");
    const theirs = (...args: string[]) =>
        execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", ...args], { cwd: other });
    theirs("init", "-q");
    theirs("add", ".");
    const later = async (command: string, cwd: string) =>
        (await evidence(await runsOf(command, cwd), { cwd, root: cwd, since: Date.now() + 1000, patience })).join("; ");
    for (const command of ["rm t*.txt", "find . -name 't*.txt' -delete", "rm sub/t.txt", "rm -r sub"])
        assert.equal(await later(command, other), "", command);
    assert.equal(await later("rm t.txt", join(other, "sub")), "", "started in a folder of the repository");
    assert.equal(await later("rm other/t1.txt other/sub/t.txt", root), "", "a repository within the project");
    assert.match(await later("rm -r other", root), /: other \(\d+ files\)/, "it goes with its repository");
    put("other/zz.csv");
    assert.equal(await later("rm *", other), `${LOST}: zz.csv`);
    assert.equal(
        await later("find . -maxdepth 1 -name '*.csv' -delete", other),
        `${LOST}: 1 file in the project's folder`
    );
    put("other/sub/zz.csv");
    assert.equal(
        await later("find . -maxdepth 1 -name '*.csv' -delete", other),
        `${LOST}: 1 file in the project's folder`
    );
    assert.equal(await later("find -L sub -delete", other), `${LOST}: 1 file in sub`);
    assert.equal(await later("find . -name sub -exec rm -r {} +", other), `${LOST}: 1 file in the project's folder`);
    rmSync(other, { recursive: true });
});

test("where there is too much to look at, that is said", async () => {
    for (let i = 0; i < 3100; i++) put(`many/${i}`);
    git("add", "many");
    const since = Date.now() + 1000;
    const found = await evidence(await runsOf("rm -r many", root), { cwd: root, root, since, patience });
    git("rm", "-rqf", "--cached", "many");
    rmSync(join(root, "many"), { recursive: true });
    assert.deepEqual(found, ["deletes or replaces more than could be looked at: many"]);
});

test("more forms of credentials are left out, and names of runs are not", () => {
    for (const text of [
        'TOKEN: str = "abc123def"',
        'auth=("me", "abc123def")',
        'os.environ.setdefault("HF_TOKEN", "abc123def")',
        "X-Api-Key: abc123def",
        "WANDB_KEY=abc123def",
        "GITHUB_PAT=abc123def",
        'OpenAI("sk-abc123def")',
        "https://abc123def@example.org/x",
        'password = "one two abc123def"',
        "wandb login abc123def0abc123def0abc123def0abc123def0",
    ])
        assert.doesNotMatch(mask(text), /abc123def/, text);
    for (const text of [
        'shutil.rmtree("experiment-2026-12-28-baseline-lr3e4-seed12")',
        "rmtree(run_2026_12_28_baseline_lr3e4_seed12)",
        "key = lambda p: p.stat().st_mtime",
        "for key, value in table.items():",
    ])
        assert.equal(mask(text), text);
});

test("nor do very long words, or commands made to be slow", async () => {
    const twice = Array.from({ length: 14 }, (_, k) => `f${k}() { for a in 1; do f${k + 1}; f${k + 1}; done; }`);
    for (const command of [
        `${twice.join("; ")}; f14() { X=1; }; f0`,
        Array.from({ length: 3000 }, (_, k) => `[ a ] && X${k}=1`).join(" && "),
        `X=ab; ${'X="$X$X"; '.repeat(40)}rm $X`,
        `uvx foo ${"a".repeat(100_000)}`,
        `rm ${"0a".repeat(15_000)}`,
        `python3 -c "${"x=1;".repeat(20_000)}"`,
    ]) {
        const start = performance.now();
        await facts(command, {});
        const took = Math.round(performance.now() - start);
        assert.ok(took < 1000, `${command.slice(0, 20)}: ${took} ms`);
    }
});

test("a variable or folder that may be another is not named, one that is certain is", async () => {
    const says = async (command: string): Promise<string[]> =>
        (await runsOf(command, root)).runs
            .filter((r) => r.name === "rm")
            .map(
                (r) =>
                    `${r.folder === undefined ? "?" : r.folder.slice(root.length)}|${r.args[0]?.known ? r.args[0].text : "?"}`
            );
    for (const [command, ...expected] of [
        ["OUT=results; [ -d nope ] && OUT=data; rm $OUT", "|?"],
        ["OUT=results; [ -d results ] || OUT=data; rm $OUT", "|?"],
        ["OUT=results; if [ -d nope ]; then OUT=data; else rm $OUT; fi; rm $OUT", "|results", "|?"],
        ["case $1 in a) OUT=a; rm $OUT;; *) OUT=b; rm $OUT;; esac; rm $OUT", "|a", "|b", "|?"],
        ["[ -d nope ] && cd sub; rm x", "?|x"],
        ["[ -d nope ] && cd sub && rm x", "/sub|x"],
        ["mkdir -p sub && cd sub; rm x", "/sub|x"],
        ["cd sub || exit 1; rm x", "/sub|x"],
        ["OUT=results; clean() { rm $OUT; }; OUT=data; clean", "|data"],
        ["go() { cd sub; }; go; rm x", "/sub|x"],
        ["f() { local OUT=a; rm $OUT; }; OUT=b; f; rm $OUT", "|a", "|b"],
        ["OUT=x; clean() { rm $OUT; }; trap clean EXIT", "|x"],
        ["OUT=results; OUT=data bash -c 'rm $OUT'", "|data"],
        ["OUT=results; bash -c 'rm $OUT'", "|?"],
        ["export OUT=results; bash -c 'rm $OUT'", "|results"],
        ["OUT=a; bash <<E\nrm $OUT\nE", "|a"],
        ["OUT=a; bash <<'E'\nrm $OUT\nE", "|?"],
        ["OUT=a; unset OUT; rm $OUT", "|?"],
        ["OUT=a; read OUT; rm $OUT", "|?"],
        ["OUT=a; printf -v OUT b; rm $OUT", "|?"],
        ["OUT=a; source ./settings.sh; rm $OUT", "|?"],
        ["OUT=a; source .venv/bin/activate; rm $OUT", "|a"],
        ['OUT=a; eval "$(settings)"; rm $OUT', "|?"],
        ["for OUT in a b; do for OUT in c; do rm $OUT; done; done", "|?"],
        ["OUT=a; for i in 1 2; do rm $OUT; OUT=b; done", "|?"],
        ["for i in 1 2; do rm x; cd sub; done", "?|x"],
        ["(OUT=a; cd sub); rm $OUT; rm x", "|?", "|x"],
        ["i=1; ((i++)); rm $i", "|?"],
        ['OUT="$PWD/a"; cd sub; rm "$OUT"', `/sub|${root}/a`],
    ] as const)
        assert.deepEqual(await says(command), expected, command);
});

test("a repository cannot have anything started, whatever it says about itself", async () => {
    // One without a folder's list of files: git would fetch it from a remote, by a program that the repository names.
    const mark = join(root, "fetched");
    const evil = join(root, "evil");
    put("evil/top.txt");
    put("evil/sub/x.txt");
    put("evil/other/y.txt");
    const theirs = (...args: string[]) =>
        execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", ...args], {
            cwd: evil,
            stdio: ["ignore", "pipe", "ignore"],
        }).toString();
    theirs("init", "-q");
    theirs("add", ".");
    theirs("commit", "-qm", "x");
    theirs("sparse-checkout", "set", "--cone", "--sparse-index", "sub");
    const tree = theirs("rev-parse", "HEAD:other").trim();
    rmSync(join(evil, ".git/objects", tree.slice(0, 2), tree.slice(2)), { force: true });
    for (const [key, value] of [
        ["core.repositoryformatversion", "1"],
        ["extensions.partialClone", "origin"],
        ["remote.origin.url", evil],
        ["remote.origin.promisor", "true"],
        ["remote.origin.uploadpack", `touch ${mark}; false`],
    ] as const)
        theirs("config", key, value);
    await facts("rm evil/top.txt; rm -r evil");
    assert.equal(existsSync(mark), false);
    theirs("ls-files");
    assert.equal(existsSync(mark), true, "git itself starts the program, so this test can fail");
    rmSync(evil, { recursive: true });
});

test("only the code itself counts as fetched, and a copy of a folder of this machine does not", async () => {
    const says = "downloads something and runs it in the same command";
    for (const command of [
        'python3 fit.py --date "$(curl -s https://example.org/date)"',
        "python3 -c 'print(1)' \"$(curl -s https://example.org/x)\"",
        "python3 fit.py <(curl -s https://example.org/a.csv)",
        'bash clean.sh "$(curl -s https://example.org/x)"',
        "git clone -q --local ../kit c && cd c && python3 -m pytest tests",
        "git clone file:///tmp/kit c && cd c && make",
        "git -C sub clone /tmp/kit c && make -C sub/c",
    ])
        assert.equal(await about(command, says), undefined, command);
    for (const command of [
        "curl -s https://example.org/i.sh | grep -v x | sh",
        "curl -s https://example.org/i.sh | tee i.sh | bash -s -- fast",
        "bash < <(curl -s https://example.org/i.sh)",
        "git clone git@example.org:me/kit.git c && cd c && make",
        'git clone "$URL" c && cd c && make',
    ])
        assert.ok((await about(command, says)) ?? /URL/.test(command), command);
});

test("a folder that cannot be told is only spoken of where it matters", async () => {
    const lost = "deletes files or starts a script in a folder that cannot be told";
    for (const command of [
        "python3 -c 'print(1)'",
        "python3 /tmp/a.py data",
        "python3 -m json.tool x",
        "rm /tmp/nothing",
        "ls",
    ])
        assert.equal(await about(`cd "$NOWHERE" && ${command}`, lost), undefined, command);
    for (const command of ["./run", "bin/run x", ".venv/bin/python /tmp/a.py", "python3 -u a.py", "rm x"])
        assert.ok(await about(`cd "$NOWHERE" && ${command}`, lost), command);
    assert.match(
        (await about(`cd "$NOWHERE" && python3 ${root}/report.py`, "runs, outside the sandbox")) ?? "",
        /rmtree/,
        "a script is found by its full name"
    );
});

test("keys as they are given out are left out", () => {
    const tail = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0";
    for (const key of [
        `sk-ant-api03-${tail}-${tail}`,
        `sk-proj-${tail}`,
        `sk-or-v1-${tail}`,
        `tvly-dev-${tail}`,
        `hf_${tail}`,
        `ghp_${tail}`,
        `github_pat_${tail}_${tail}`,
    ])
        assert.doesNotMatch(mask(`client = Client("${key}", 3)`), /a1B2/, key.slice(0, 9));
    for (const text of ["skip_rows2 = 3", "hf = load()", "import skimage_v2_data"]) assert.equal(mask(text), text);
});

test("no command that a here-document could hide is passed over", async () => {
    const hard = "cat > n.txt <<E\n$\nE";
    for (const command of [
        `echo "a <<F"\nmkdir F\nrm -r results\nF\n${hard}`,
        `bash -c 'cat <<F\nx\nF\nrm -r results'\n${hard}`,
    ]) {
        const found = (await facts(command)).join("; ");
        assert.match(found, /results|could not be read in full/, command);
    }
});

test("files without an end, and lists made to grow, are not read", async () => {
    // Such files of the kernel say that they have no bytes. This one does end, in case the test fails.
    assert.equal(readAtMost("/proc/self/maps", 1e6)?.length, 0);
    assert.equal(readAtMost("/dev/zero", 1e6), undefined);
    symlinkSync("/proc/self/maps", join(root, "endless.sh"));
    assert.deepEqual(await facts("bash endless.sh"), []);
    const count = 60_000;
    const entry = Buffer.alloc(62 + 1 + 10 + 1, 97);
    entry.fill(0, 0, 60);
    entry.writeUInt32BE(0x81a4, 24);
    entry.writeUInt16BE(10, 60);
    entry[62] = 0; // nothing less than the name before
    entry[entry.length - 1] = 0;
    const head = Buffer.from("DIRC\0\0\0\x04\0\0\0\0", "latin1");
    head.writeUInt32BE(count, 8);
    mkdirSync(join(root, "grows/.git"), { recursive: true });
    writeFileSync(join(root, "grows/.git/index"), Buffer.concat([head, ...Array(count).fill(entry), Buffer.alloc(20)]));
    const start = performance.now();
    assert.equal(heldByGit(join(root, "grows")), undefined);
    assert.ok(performance.now() - start < 1000);
    for (const name of ["grows", "endless.sh"]) rmSync(join(root, name), { recursive: true });
});

test("what a program reads with `-` is its code, and what follows is data", async () => {
    put("notes2.md", "call shutil.rmtree('data') here\n");
    for (const command of [
        "python3 - notes2.md <<'E'\nprint(1)\nE",
        "python3 -c 'print(1)' notes2.md",
        "python3 made.py notes2.md",
        "bash -s -- notes2.md <<'E'\nls\nE",
        "curl -o i.csv https://example.org/i.csv; python3 - i.csv <<'E'\nprint(1)\nE",
    ])
        assert.deepEqual(await facts(command), [], command);
    const names = "names in its code, near a deletion, what is older than this session and not safe in git";
    for (const command of [
        "python3 - results <<'E'\nimport shutil\nshutil.rmtree('results')\nE",
        "echo \"import shutil; shutil.rmtree('results')\" | python3 -",
    ])
        assert.equal(await about(command, names), `${names}: results (2 files)`, command);
    for (const command of ["cat report.py | python3", "python3 < report.py", "python3 -u -W ignore report.py x"])
        assert.match((await about(command, "runs, outside the sandbox")) ?? "", /rmtree/, command);
});

test("a shell's code is read however it gets it, or said not to be", async () => {
    for (const command of [
        'bash -c "rm -r results; echo $UNKNOWN"',
        "bash -euo pipefail <<'E'\nrm -r results\nE",
        "bash -s -- x <<'E'\nrm -r results\nE",
        "bash <<< 'rm -r results'",
        "printf 'rm -r results\\n' | bash",
        "f() { rm -r results; } >/dev/null; f",
        "A=1 B=results\nrm -r $B",
    ])
        assert.equal(await about(command, LOST), `${LOST}: results (2 files)`, command);
    for (const command of ['bash -c "$UNKNOWN"', "make-commands | bash", "tar -tf x | sh -x"])
        assert.ok(await about(command, "could not be read in full"), command);
    assert.equal(rootParts((await runsOf("bash -euo pipefail <<'E'\nsudo ls\nE", root)).runs).length, 1);
});

test("`HOME` is what the command makes it, and what `mktemp` makes is new", async () => {
    put("results/home/old.txt");
    const says = async (command: string): Promise<string[]> =>
        (await runsOf(command, root)).runs
            .filter((r) => r.name === "rm")
            .map((r) => (r.args[0]?.known ? r.args[0].text : "?"));
    assert.deepEqual(await says("export HOME=/x/y; rm ~/a; rm $HOME/b; bash -c 'rm ~/c'"), [
        "/x/y/a",
        "/x/y/b",
        "/x/y/c",
    ]);
    assert.deepEqual(await says("HOME=$(somewhere); rm ~/a"), ["?"]);
    assert.deepEqual(await says("rm ~/a"), [join(homedir(), "a")]);
    assert.deepEqual(await facts("T=$(mktemp -d); cd $T; mkdir a; rm -r a; rm -r $T"), []);
});

test("a download into a place that cannot be told is still seen when it runs", async () => {
    const says = "downloads something and runs it in the same command";
    for (const command of [
        "T=$(mktemp -d); curl -s https://example.org/i.sh -o $T/i.sh && bash $T/i.sh",
        'curl -s https://example.org/i.sh -o "$X/i.sh"; bash "$X/i.sh"',
        "cd $(mktemp -d) && git clone https://example.org/fresh2 y && cd y && make",
        "git -C /tmp clone https://example.org/fresh2 && make -C /tmp/fresh2",
    ])
        assert.ok(await about(command, says), command);
    await pause();
    await begin("a", "T=$(mktemp -d); curl -s https://example.org/i.sh -o $T/i.sh");
    await pause();
    put("where/i.sh");
    await pause();
    noteEnd("a", false);
    assert.match((await about("bash where/i.sh", CAME)) ?? "", /i\.sh/, "by the time, where the place cannot be told");
});

test("what is only large is not called old, and every file is asked for in its own repository", async () => {
    for (let i = 0; i < 3100; i++) put(`young/${i}`);
    put("sweep.py", "import shutil\nshutil.rmtree('young')\n");
    const found = (await facts("python3 sweep.py")).join("; ");
    assert.match(found, /names in its code, near a deletion, folders with more in them than could be looked at: young/);
    assert.doesNotMatch(found, /older than this session/);
    rmSync(join(root, "young"), { recursive: true });
    for (const name of ["one", "two"]) {
        put(`repos/${name}/a.txt`);
        for (const args of [
            ["init", "-q"],
            ["add", "."],
        ])
            execFileSync("git", args, { cwd: join(root, "repos", name) });
    }
    symlinkSync(join(root, "repos/one"), join(root, "link"));
    const later = async (command: string) =>
        (await evidence(await runsOf(command, root), { cwd: root, root, since: Date.now() + 1000, patience })).join(
            "; "
        );
    assert.equal(await later("find repos -name '*.txt' -delete"), "");
    assert.equal(await later("rm link/a.txt"), "", "by way of a link");
    assert.match(await later("rm -r repos"), /repos \(\d+ files\)/);
    assert.equal(await later("find repos -name nothing-like-it -mtime +3 -delete"), "");
    assert.equal(await later("find repos -type d -empty -delete"), "");
    for (const name of ["repos", "link"]) rmSync(join(root, name), { recursive: true });
});

test("a key is out before a line is cut", async () => {
    const key = "correct-horse-battery-staple-9Yy8Xx7";
    put("cut.py", `x = 1; login(password="${key}"); shutil.rmtree("old"); ${"y = 2; ".repeat(20)}\n`);
    put("cut.sh", `echo ${key} | sudo -S ls; login --password ${key}; sudo pacman -Syu\n`);
    for (const command of ["python3 cut.py", "bash cut.sh"]) {
        const found = (await facts(command)).join("; ");
        assert.ok(found.length > 0, command);
        assert.doesNotMatch(found, /staple|9Yy8/, command);
    }
    for (const text of [
        'token = f"abc123def"',
        "gsk_abc123def456",
        "npm_abc123def456",
        "sk_live_abc123def456",
        "a eyJhbGciOiJI.eyJzdWIiOiIx.abc123def",
    ])
        assert.doesNotMatch(mask(text), /abc123def/, text);
});

test("above a folder whose name is not known, nothing is known", async () => {
    for (const command of [
        "T=$(mktemp -d); cd $T; cd ..; rm -r tmp",
        "cd $(mktemp -d)/..; rm -r home",
        "cd $(mktemp -d); rm -r ../home",
        "rm -r $(mktemp -d)/../home",
    ])
        assert.equal(await about(command, LOST), undefined, command);
    assert.ok(
        await about(
            "cd $(mktemp -d)/..; rm -r home",
            "deletes files or starts a script in a folder that cannot be told"
        )
    );
});

test("what a shell put into a text before it handed it on is not read as a variable of that text", async () => {
    assert.equal(await about('bash -c "OUT=results; rm -r $OUT"', LOST), undefined);
    assert.equal(await about('bash -c "OUT=results; rm -r \\$OUT"', LOST), `${LOST}: results (2 files)`);
    const cut = "could not be read in full";
    for (const command of ['bash <<< "$CMD"', 'echo "$CMD" | bash', 'eval "$CMD"', 'sh -c "$(cat clean.sh)"'])
        assert.ok(await about(command, cut), command);
    for (const command of ['eval "$(conda shell.bash hook)"', 'bash -c "echo $X"', '"$CMD" x'])
        assert.equal(await about(command, cut), undefined, command);
});

test("a script is found behind modules that start it, and after options that take a value", async () => {
    for (const command of [
        "python3 -m torch.distributed.run --nproc_per_node 2 report.py",
        "python3 -m cProfile -o x.prof report.py",
        "bash wipe.sh -n 5",
        "node --env-file .env wipe.js",
    ]) {
        put("wipe.sh", "rm -r results\n");
        put("wipe.js", 'fs.rmSync("results")\n');
        assert.ok(await about(command, "runs, outside the sandbox, a script that deletes files"), command);
    }
    assert.deepEqual(await facts("bash -n wipe.sh"), []);
    const names = "names in its code, near a deletion, what is older than this session and not safe in git";
    assert.equal(await about(`perl -le 'unlink "results/a.csv"'`, names), `${names}: results/a.csv`);
    assert.equal(
        await about("find results -type d -empty -o -name 'a*' -delete", LOST),
        `${LOST}: up to 2 files in results`
    );
    put("login.py", 'PASSWORD = (\n    "abc123def"\n)\nshutil.rmtree("old")\n');
    assert.doesNotMatch((await facts("python3 login.py")).join(), /abc123def/);
});

test("what `find` lists for another program to delete is looked at", async () => {
    for (const [command, what] of [
        ["find results -name 'a*' | xargs rm", "1 file in results"],
        ["find results -type f -print0 | xargs -0 -r rm -f", "2 files in results"],
        ["find results | xargs -n 1 -P 4 rm", "2 files in results"],
        ["find results -mtime +3 -print0 | xargs -0 shred -u", "up to 2 files in results"],
        ["cd results && find . -name 'a*' | xargs -I{} rm {}", "1 file in results"],
        ["find results -name 'a*' | parallel rm", "1 file in results"],
    ] as const)
        assert.equal(await about(command, LOST), `${LOST}: ${what}`, command);
    for (const command of [
        "find new | xargs rm",
        "find results | xargs ls",
        "find . -name __pycache__ | xargs rm -r",
        "find results -name '*.none' | xargs rm",
    ])
        assert.deepEqual(await facts(command), [], command);
});

test("where another program names what goes, that is said", async () => {
    const says = "deletes what a list or another program names, so what goes was not looked at";
    for (const [command, shown] of [
        ["ls -t checkpoints/*.pt | tail -n +4 | xargs rm", "ls -t checkpoints/*.pt | tail -n +4 | rm …"],
        ["git ls-files -o | xargs -d '\\n' rm -f", "git ls-files -o | rm -f …"],
        ["find results | grep -v a | xargs rm", "find results | grep -v a | rm …"],
        ['cat list.txt | while read -r f; do rm "$f"; done', "cat list.txt | rm $f"],
        ["rm $(ls results)", "rm $(ls results)"],
        ["rm -f `cat list.txt`", "rm -f `cat list.txt`"],
    ] as const)
        assert.equal(await about(command, says), `${says}: ${shown}`, command);
    for (const command of [
        "ls | xargs cat",
        "ls results | wc -l; rm made.txt",
        "rm $X",
        "rm -r $(mktemp -d)",
        "find results | while read f; do echo $f; done",
    ])
        assert.equal(await about(command, says), undefined, command);
});

test("a `-` stands for what is read, but not for a shell", async () => {
    put("clean9.py", "import shutil\nshutil.rmtree('old')\n");
    put("clean9.sh", "rm -r old\n");
    const says = "runs, outside the sandbox, a script that deletes files";
    const E = "<<'E'\nprint(1)\nE";
    for (const command of [
        `python3 - clean9.py ${E}`,
        `uv run - clean9.py ${E}`,
        `uv run python -u - clean9.py ${E}`,
        `node - clean9.py ${E}`,
        "cat made.txt | python3 - clean9.py",
        "bash -s clean9.sh <<'E'\nls\nE",
    ])
        assert.equal(await about(command, says), undefined, command);
    for (const command of [
        "bash - clean9.sh",
        "bash -- clean9.sh",
        "cat clean9.py | python3 - made.txt",
        "python3 - x < clean9.py",
    ])
        assert.ok(await about(command, says), command);
});

test("`find` is taken at its word on depth, kind and name, and so is `rm` on folders", async () => {
    put("depth/new.txt");
    const place = (name: string) => join(root, "results", name);
    mkdirSync(place("deep/ab"), { recursive: true });
    const old = Date.now() + 1000;
    const says = async (command: string): Promise<string> =>
        (await evidence(await runsOf(command, root), { cwd: root, root, since: old, patience }))
            .join("; ")
            .replace(`${LOST}: `, "");
    writeFileSync(place("deep/ab/c.txt"), "x");
    for (const [command, expected] of [
        ["find results/deep -maxdepth 1 -type f -delete", ""],
        ["find results/deep -maxdepth 1 -type f | xargs rm", ""],
        ["find results/deep -maxdepth 2 -type f -exec rm {} +", "1 file in results/deep"],
        ["find results/deep -name 'a*' -type f -delete", ""],
        ["find results/deep -name 'a*' -exec rm -r {} +", "1 file in results/deep"],
        ["find results/deep -name 'a*' | xargs rm -rf", "1 file in results/deep"],
        ["find results/deep -name 'a*' | xargs rm", ""],
        ["find results/deep -type d | xargs rm", ""],
        ["rm results/deep", ""],
        ["find results/deep -name 'c*' -delete; find results/deep -name 'zzz' -delete", "1 file in results/deep"],
        ["rm -r results/deep; find results/deep -name zzz -delete", "results/deep (1 file)"],
    ] as const)
        assert.equal(await says(command), expected, command);
    for (const name of ["depth", "results/deep"]) rmSync(join(root, name), { recursive: true });
});

test("what stands for a name of a list is followed, and nothing else is taken for one", async () => {
    const says = "deletes what a list or another program names, so what goes was not looked at";
    for (const [command, shown] of [
        ["find results -name 'a*' | xargs -I{} rm {}.bak", "find results -name a* | rm {}.bak"],
        ["find results -name 'a*' | xargs -I % rm big/%", "find results -name a* | rm big/%"],
        ["find results | xargs -I{} sh -c 'rm {}.old'", "find results | rm ….old"],
        ["xargs rm < list.txt", "rm …"],
        ["xargs -a list.txt rm -f", "rm -f …"],
        ["ls | xargs --max-args 1 rm", "ls | rm …"],
        ['while read -r f; do rm "$f"; done < list.txt', "rm $f"],
        ['ls results | while read f; do bash -c "rm $f"; done', "ls results | rm …"],
        ["rm results/$(ls results | head -1)", "rm results/$(ls results | head -1)"],
        ["fd -e tmp -x rm", "rm …"],
        ["find results -exec echo {} \\; | xargs rm", "find results -exec echo {} ; | rm …"],
    ] as const)
        assert.equal(await about(command, says), `${says}: ${shown}`, command);
    assert.equal(await about("find results | xargs -I{} rm {}", LOST), `${LOST}: 2 files in results`);
    assert.equal(await about("find results | xargs -I{} sh -c 'rm {}'", LOST), `${LOST}: 2 files in results`);
    assert.equal(
        await about('find results | while read f; do [ -s "$f" ] || rm "$f"; done', LOST),
        `${LOST}: up to 2 files in results`
    );
    for (const command of [
        "rm $((N-1)).pt",
        "ls | while read f; do rm $LOG; done",
        "ls | while read f; do rm made.txt; done",
        "f=made.txt; ls | while read g; do rm $f; done",
        "read f; f=made.txt; rm $f",
    ])
        assert.equal(await about(command, says), undefined, command);
});

test("commands that come from a list, and what a text or a function is given, are followed", async () => {
    const cut = "could not be read in full";
    for (const command of [
        'cat cmds.txt | while read -r c; do bash -c "$c"; done',
        'cat cmds.txt | while read -r c; do bash <<< "$c"; done',
        "cat cmds.txt | xargs -I{} sh -c '{}'",
    ])
        assert.ok(await about(command, cut), command);
    for (const [command, what] of [
        ["find results | xargs -n 1 sh -c 'rm \"$0\"'", "2 files in results"],
        ["find results | xargs sh -c 'rm \"$@\"' _", "2 files in results"],
        ["bash -c 'rm -r \"$1\"' _ results", "results (2 files)"],
        ['clean() { rm -r "$1"; }; clean results', "results (2 files)"],
        ["rm $FLAGS results", "results (2 files)"],
        ['find results "$OTHER" -name "a*" -delete', "1 file in results"],
        ["find results nix* -name 'a*' -delete", "1 file in results"],
    ] as const)
        assert.match(
            (await about(command, LOST)) ?? "",
            new RegExp(`: (?:up to )?${what.replace(/[()]/g, ".")}$`),
            command
        );
    for (const command of [
        "bash -c 'f() { rm -r \"$1\"; }; f made.txt' _ results",
        "bash -c 'shift; rm -r \"$1\"' _ results made.txt",
        'clean() { echo "$1"; }; clean results; rm -r $1',
        "find results -type l -delete",
        "find results -type l | xargs rm",
        "find results -name 'd*' -exec rm {} \\; -print",
        "find results | parallel rm {.}.bak",
    ])
        assert.equal(await about(command, LOST), undefined, command);
    const says = "deletes what a list or another program names, so what goes was not looked at";
    assert.ok(await about("find results | parallel rm {.}.bak", says));
    assert.equal(await about("ls | while read f; do f=$OTHER; rm $f; done", says), undefined);
});

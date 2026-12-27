import assert from "node:assert/strict";
import { test } from "node:test";
import { judge, readShell } from "../lib/shell-reader.ts";

/** A project with a `.git`, where only a path with "/link" goes through a link. */
const place = { cwd: "/home/me/work", home: "/home/me", repository: true, leadsElsewhere: (path: string) => path.includes("/link") };
/** Stands for the user's allow rules. */
const allowed = (piece: string) => /^(?:ls|cat|cd|head|wc|du|date|file|tree|git (?:diff|log|show|status|tag)|rg|ruff|diff|true|exit)(?: |$)/.test(piece);
const settled = (command: string) => judge(command, place, allowed).settled;
const passes = (commands: string[]) => commands.forEach((c) => assert.equal(settled(c), true, `${JSON.stringify(c)}: ${judge(c, place, allowed).why}`));
const stops = (commands: string[]) => commands.forEach((c) => assert.equal(settled(c), false, JSON.stringify(c)));

test("everyday reading passes", () => {
  passes([
    "ls -la",
    "cat a.txt | grep -n 'foo bar' | sort -u | head -5",
    "cd src && grep -rn foo . 2>/dev/null | sort | wc -l",
    "find . -name '*.py' -newer a -print | sort",
    "find . \\( -name a -o -name b \\) ! -path '*/x/*'",
    "sed -n '1,40p' src/a.py; echo \"exit $?\"",
    "git diff HEAD~1 -- src/*.py | head -40",
    "[ -f a ] && echo yes || echo no",
    "printf '%s\\n' done",
    "ls \\\n  -la src # where's it",
    "# it's a comment\nls",
    "cat > notes.md <<'EOF'\nit's `x` and $y\nEOF\nwc -l notes.md",
    "LC_ALL=C sort -k2,2nr -t, a",
    "GIT_PAGER=cat git log --oneline",
    "echo \"a \\\"b\\\" \\n c$\"",
    "ls ~/work ~/other/*.log",
    "cat /proc/cpuinfo",
    "ls ~; cd ~/work/src",
    "cat a ../b; git status\ngit log",
    "cd /home/me/work && git status | head -3",
    "ls; cd src && cd sub && cat a | wc -l && ls",
    "true && cd src && cat a",
    "wc -l ./*.py src/*.py ../x/*.py; rg foo src/*.py; sort src/*.txt",
    "grep -rn --include '*.py' 'a b*c' src",
  ]);
});

test("what bash could read in another way, or what changes a later piece, is not read", () => {
  stops([
    // A value that hides a path, an option or code.
    "f=~/.bashrc; echo x > $f",
    "d=closed; cat ~/.$d/id",
    "read -r f < list; echo x > \"$f\"",
    "for f in a b; do cat $f; done",
    "x=$GITHUB_TOKEN; echo $x",
    "cat <<< \"$GITHUB_TOKEN\"",
    "echo \\\\$GITHUB_TOKEN",
    "echo \"MONGODB_URI=$MONGODB_URI\"",
    "LD_PRELOAD=./x.so ls",
    "PATH=cat ls",
    "PATH=./bin:$PATH ls",
    "IFS=/ ls",
    "PAGER=cat; git log",
    // Evaluation contexts.
    "x='a[$(rm y)]'; echo $((x))",
    "true {b[x]}<a",
    "cat $(find ~ -name id_x)",
    "echo `date`",
    "ls <(rm y)",
    "[[ x -eq 1 ]]",
    "OLDPWD=-delete; find . ~-",
    "find . ~+",
    "sed -n p ~+ a",
    "ls --x=~/y",
    // Comments, quotes and line ends.
    "x='a[$(touch y)]' # it's\necho $((x)) # it's",
    "echo $'\\'' x",
    "echo $\" hi\"",
    "# x\\\nPATH=./bin ls",
    "echo a\\\n#b; touch z",
    "ls \\\n#b\ntouch z",
    "echo a\r#b; touch z",
    "echo a\f#b; touch z",
    "echo a\\\t#b; touch z",
    "echo 'open",
    "cat <<EOF\nrun `touch z` now\nEOF",
    "cat <<EOF\nno end",
    "cat <<'A' <<'B'\nA\nB",
    "cat <<'E' \\\n x\nE\ntouch z\nE",
    "cat <<'E' 'a\nE\ntouch z\n'\nE",
    // Patterns that reach where the path rules do not look.
    "cat ~/.x*/id",
    "cat ~/*/id",
    "cat .[s]x/id",
    "cat ~/{.x,y}/id",
    "cat ~{/.x,/y}/id",
    "cat ~/.s\\sh/id",
    "cat ../*/id",
    "cd ~ && cat */id",
    // Beyond simple commands.
    "ls() { rm x; }; ls",
    "(cd x && ls)",
    "{ ls; }",
    "if true; then ls; fi",
    "time ls",
    "! ls",
    "ls 3<>x",
    "ls 2>&3",
    "ls;; ls",
    "ls >",
    "> f",
    "$HOME/bin/x",
    "l* a",
  ]);
});

test("a piece that no rule allows and that can do more than read stops the command", () => {
  stops(["rm x", "ls; rm x", "ls && python3 x.py", "true;\nrm x", "ls | xargs rm", "export A=1", "eval ls", "source a", "command rm x", "'rm' x", "\"find\" . -delete"]);
});

test("find, sort, grep, sed, test and printf pass only with options known to be harmless, however written", () => {
  stops([
    "find -delete", "find . \"-delete\"", "find . '-'delete", "find .\t-delete", "find . \\-delete", "find . -fprint out", "find . -exec rm {} +", "find . -ok rm {} \\;",
    "sort -o a b", "sort -uo/home/me/.bashrc in", "sort --output=a b", "sort --co=./evil in", "sort -T /x a", "sort --files0-from=x",
    "grep -f x a", "grep --file=x a", "grep --exclude-from=x a b",
    "sed -i 's/a/b/' a", "sed -ni 1p a", "sed -n '1e id' a", "sed 's/a/id/e' a", "sed 's/a/b/w out' a", "sed -n '1,5p;w out' a", "sed -n '1r x' a", "sed -f s a", "sed -n 1p '-i' a", "sed -n '1p\nw out' a", "sed -n '/[/p;s,]/e rm y #,x,' a", "sed 's,[,]x,y,e,' a", "sed", "sed -s", "sed *",
    "[ -v 'a[$(id)]' ]", "test -v x", "[ -f x -a y ]", "[ -f x",
    "printf -v PATH x", "printf \"-\"v 'a[$(rm y)]' x", "printf '12345%n' PATH", "printf '%-5ln' PATH", "printf '%*n' 3 PATH", "printf",
  ]);
  passes(["grep -e -f a", "grep -- -x a", "grep -A3 -rn --include='*.py' foo src", "sort -", "sed -e 's/a/b/' -e 's/c/d/2' a.txt", "sed -n '1,5p;9p' a", "sed -E 's#^[^:]+:[0-9]+:##' a", "sed 's/[^a-z]//g' a", "[ ! -e a ]", "test 3 -gt 2", "printf '%5.2f%%\\n' 3"]);
});

test("allowed commands that reach closed places or run other programs get a look", () => {
  stops([
    "cat /proc/self/environ", "cat /proc/self/en\"vir\"on", "cat < /proc/self/../self/environ", "cat /dev/fd/../environ", "cat < /proc/self/environ", "cat /proc/1/root/etc/x",
    "cat /proc/net/../../self/environ", "cat < /dev/tcp/host/80", "head -c 9 /dev/sda",
    "rg --pre ./x foo", "rg --p\"re\"=./x foo", "rg --hostname-bin ./x foo",
    "grep -r key ~", "grep -r key ~/", "grep -r key $HOME", "grep -r key /home/me", "grep -r key /home/./me", "grep -r key //home/me", "grep -r key ../", "rg -uuu key ~", "diff -r ~ /tmp/x", "git diff --no-index ~ /tmp/x",
    "grep -r key /home/m?", "grep -r key /home/*", "rg -uuu key ../../*", "rg -uuu key /$HOME", "cat ~/*",
  ]);
  passes(["grep -rn proc src", "cat src/proc/a.py", "ls environ", "cat a > /dev/null", "cat /proc/cpuinfo"]);
});

test("a path glued to an option, or one that turns back or goes through a link, gets a look", () => {
  stops(["wc --files0-from=/proc/self/environ", "date -f/proc/self/environ", "file -f/home/me/x", "git tag -F/home/me/x t", "ruff check -o/home/me/.bashrc", "diff -rN --from-file=$HOME /tmp/x", "ls -I~/x"]);
  stops(["cat a/../b", "cat x > link/../config", "cat x > link/a", "cat x > /tmp/link/a", "sort < link", "cat ../a/../../b", "cat ~/../me/x"]);
  stops(["grep -aR key .", "grep -r key link/", "rg -L key", "rg -uuL key", "rg --follow key", "rg key link", "diff -r a b", "diff --recursive a b", "find -L . -name a"]);
});

test("losing a branch or a tag, or contacting a server, gets a look", () => {
  const git = (c: string) => judge(c, { ...place, repository: true }, () => true).settled;
  for (const c of ["git branch -D x", "git branch --delete x", "git branch --del x", "git branch -f main x", "git branch -M x", "git -C branch branch -d x", "git tag -d v1", "git tag -af v1", "git remote update", "git remote show origin", "git remote add -f x https://example.org", "git remote set-head origin -a"]) assert.equal(git(c), false, c);
  for (const c of ["git branch", "git branch -a", "git branch -vv", "git branch --merged", "git branch --contains x", "git branch new", "git tag -l", "git tag v1", "git tag --format=x", "git remote -v", "git remote add x https://example.org", "git diff -M", "git log -D x"]) assert.equal(git(c), true, c);
});

test("an option that names a list of files gets a look", () => {
  stops(["wc --files0-from=.list", "wc -l --files0=.list", "du --fi=.list", "file -f .list", "file -bf .list", "git diff --pathspec-from-file=.list"]);
  passes(["wc -lc a", "du -sh src", "file a", "git diff --stat"]);
  for (const c of ["md5sum -c .list", "sha256sum --check .list", "tree --fromfile .list"]) assert.equal(judge(c, place, () => true).settled, false, c);
});

test("a cd counts only into the project, and only for what hangs on its success", () => {
  stops([
    "cd sub; ls", "cd sub\nls", "cd sub || ls", "cd sub & ls", "cd sub | ls", "cat a | cd sub && ls", "rm x || cd sub && ls", "cd sub && ls; cat a", "cd sub && ls & rg foo src", "cd sub && ls || cat a",
    "cd ~/other && ls", "cd /tmp && ls", "cd .. && ls", "cd && ls", "cd - && ls", "cd a b && ls", "cd s* && ls", "cd link && ls", "cd sub && cat ../a", "cd sub && cat x > ../a", "cd sub && cd .. && ls",
    "cd sub && git status", "cd ~/.config/fish && git diff --no-index --output=zz.fish /dev/null x",
  ]);
  passes(["cd /home/me/work; git status\ncat ../a", "cd ~/work || ls", "cd $HOME/work/ && ls; rg foo src"]);
  assert.equal(judge("cd sub && ls", { ...place, cdpath: true }, allowed).settled, false);
  assert.equal(judge("cd ./sub && ls", { ...place, cdpath: true }, allowed).settled, true);
  assert.equal(judge("git status", { ...place, repository: false }, allowed).settled, false);
});

test("a quoted ~ or $HOME is not the home folder", () => {
  stops(["cd '~/work/sub' && ls", "cat \"~/x\"", "cat '$HOME/x'", "cat \"\\$HOME/x\"", "cat \\$HOME/x", "cat \"\"~/x", "cat ''\"$HOME\"x"]);
  passes(["cat \"$HOME/work/x\"", "grep '^~' a", "grep 'a$' b", "ls a~"]);
});

test("a pattern that could match a file named like an option passes only where that is harmless", () => {
  stops(["rg foo *", "rg foo \"\"*", "rg foo -*", "rg foo --pr*", "sort \"\"*", "sort *", "sed p \"\"*", "sed -n p *", "find . -name \"\"*", "find *", "git diff *", "tree ?x", "wc -l *.py", "md5sum *", "ruff check [a]*", "cat a > *"]);
  passes(["ls *", "cat *.py", "grep -n foo *.py", "head -3 *.md", "rg foo ./*", "sort src/*", "sed -n p src/*"]);
});

test("long input is judged at once", () => {
  const start = process.cpuUsage(); // not the clock, which a busy machine stretches
  for (const c of ["cd a && ".repeat(2000) + "ls", `ls ${"*".repeat(100_000)}`, `sed -n '1${" ".repeat(100_000)}' a`, `sed -n '1${" ".repeat(9_000)}' a`, `ls ${"a/".repeat(4_900)}`, `ls ${"a ".repeat(50_000)}`, `cat > f <<'E'\n${"x\n".repeat(200_000)}E`, `echo "${"\\n".repeat(4_900)}"`, `printf '${"%".repeat(9_999)}'`]) judge(c, place, allowed);
  const ms = process.cpuUsage(start).user / 1000;
  assert.ok(ms < 1500, `${ms} ms`);
});

test("words are what the program receives", () => {
  const reading = readShell("p 'a b'\"c\\\"d\" e\\;f ~/g \"$HOME/h\" i*.j > k 2>&1");
  assert.ok("pieces" in reading);
  assert.deepEqual(reading.pieces.map((p) => [p.words.map((w) => w.text), p.files.map((f) => f.text)]), [[["p", 'a bc"d', "e;f", "~/g", "$HOME/h", "i*.j"], ["k"]]]);
});

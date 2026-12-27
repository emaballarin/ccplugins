import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { fillPaths, parseSkillCommand, pluginName, pluginRoot, skillBlock } from "../lib/skills.ts";

const dir = mkdtempSync(join(tmpdir(), "pi-skills-"));
after(() => rmSync(dir, { recursive: true }));
const real = join(dir, "plugins", "mindfunnel");
mkdirSync(join(real, ".claude-plugin"), { recursive: true });
mkdirSync(join(real, "skills", "dump"), { recursive: true });
writeFileSync(join(real, ".claude-plugin", "plugin.json"), '{"name":"mf"}');
writeFileSync(
  join(real, "skills", "dump", "SKILL.md"),
  "---\nname: dump\n---\n\nRead ${CLAUDE_PLUGIN_ROOT}/references/x.md and ${CLAUDE_SKILL_DIR}/k.py; keep ${HOME}.\n\n---\n\nend\n",
);
mkdirSync(join(dir, "farm"));
symlinkSync(join(real, "skills", "dump"), join(dir, "farm", "mf-dump"));
const skill = { name: "dump", path: join(dir, "farm", "mf-dump", "SKILL.md") };

test("paths resolve through the farm's symlink to the real plugin", () => {
  assert.equal(pluginRoot(skill.path), real);
  const text = skillBlock(skill, " now ");
  assert.ok(text.includes(`Read ${real}/references/x.md and ${real}/skills/dump/k.py; keep \${HOME}.`));
  assert.ok(text.startsWith(`<skill name="dump" location="${skill.path}">\n`));
  assert.ok(text.endsWith("\n\n---\n\nend\n</skill>\n\nnow"), "only the frontmatter goes, not a later rule");
});

test("names follow Claude Code, from the link or from plugin.json", () => {
  assert.equal(pluginName(skill), "mf:dump");
  assert.equal(pluginName({ name: "dump", path: join(real, "skills", "dump", "SKILL.md") }), "mf:dump");
});

test("a skill outside any plugin keeps its text and gets no plugin name", () => {
  mkdirSync(join(dir, "farm", "herdr"));
  const plain = { name: "herdr", path: join(dir, "farm", "herdr", "SKILL.md") };
  writeFileSync(plain.path, "${CLAUDE_PLUGIN_ROOT}");
  assert.equal(pluginName(plain), undefined);
  assert.equal(fillPaths("${CLAUDE_PLUGIN_ROOT}", plain.path), "${CLAUDE_PLUGIN_ROOT}");
});

test("only /skill:<name> parses", () => {
  assert.deepEqual(parseSkillCommand("/skill:dump a\nb"), { name: "dump", args: "a\nb" });
  assert.deepEqual(parseSkillCommand("/skill:dump"), { name: "dump", args: "" });
  assert.equal(parseSkillCommand("see /skill:dump"), undefined);
});

test("every shipped skill expands with no variable left", () => {
  const root = join(import.meta.dirname, "..", "..", "plugins");
  let seen = 0;
  for (const p of readdirSync(root)) {
    let names: string[] = [];
    try {
      names = readdirSync(join(root, p, "skills"));
    } catch {
      continue; // hook-only plugins ship no skills
    }
    for (const name of names) {
      assert.doesNotMatch(skillBlock({ name, path: join(root, p, "skills", name, "SKILL.md") }), /\$\{CLAUDE_(PLUGIN_ROOT|SKILL_DIR)\}/, `${p}/${name}`);
      seen++;
    }
  }
  assert.ok(seen >= 31, `${seen} skills`);
});

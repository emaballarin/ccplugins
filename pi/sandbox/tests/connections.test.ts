import assert from "node:assert/strict";
import { test } from "node:test";
import { connectionCheck, type Running, type Verdict } from "../lib/connections.ts";
import { question } from "../lib/site-reviewer.ts";

/** A check with a stand-in reviewer, and what it was asked and has remembered. */
function setup(answer: (site: string) => Verdict | Error, running: Running[] = [{ id: "a", command: "python3 a.py" }]) {
  const asked: string[] = [];
  const remembered: string[] = [];
  const told: string[] = [];
  const judge = async (site: string, commands: readonly string[]) => {
    asked.push(`${site} ${commands.join("|")}`);
    const given = answer(site);
    if (given instanceof Error) throw given;
    return given;
  };
  const check = connectionCheck({ isOpen: async (host) => host !== "10.0.0.1", running: () => running, judge, remember: (id, site) => void remembered.push(`${id} ${site}`), refused: (id, reason) => void told.push(`${id} ${reason}`) });
  return { check, asked, remembered, running, told };
}

test("a site is judged once per command, and an approval is kept for that command", async () => {
  const { check, asked, remembered, running } = setup(() => ({ allow: true }));
  assert.deepEqual(await Promise.all([check({ host: "x.org", port: 443 }), check({ host: "x.org", port: 443 })]), [true, true]);
  assert.deepEqual(asked, ["x.org:443 python3 a.py"], "two connections at once are one question");
  assert.equal(await check({ host: "x.org", port: 80 }), true);
  running.push({ id: "b", command: "curl x.org" });
  assert.equal(await check({ host: "x.org", port: 443 }), true);
  assert.deepEqual(asked.slice(1), ["x.org:80 python3 a.py", "x.org:443 python3 a.py|curl x.org"], "another command is another question");
  assert.deepEqual(new Set(remembered), new Set(["a x.org:443", "a x.org:80", "b x.org:443"]));
});

test("a refusal reaches the command and lasts; a failure refuses and is asked again", async () => {
  const no = setup(() => ({ allow: false, reason: "a paste site" }));
  for (let i = 0; i < 2; i++) assert.deepEqual(await no.check({ host: "p.org", port: 443 }), { allow: false, reason: "a paste site" });
  assert.equal(no.asked.length, 1);
  assert.deepEqual([...new Set(no.told)], ["a a paste site"]);
  no.running.push({ id: "b", command: "sleep 3" });
  await no.check({ host: "p.org", port: 443 });
  assert.match(no.told.at(-1) ?? "", /^b a paste site \(2 commands were running, so it may have been another one\)$/);
  assert.deepEqual(no.remembered, []);
  const broken = setup(() => new Error("timeout"));
  for (let i = 0; i < 2; i++) assert.match((await broken.check({ host: "p.org", port: 443 }) as { reason: string }).reason, /timeout/);
  assert.equal(broken.asked.length, 2);
});

test("the local network is refused without a question, and without a reviewer public sites are open", async () => {
  const { check, asked } = setup(() => ({ allow: true }));
  const closed = { allow: false, reason: "the local network and this machine are closed to the sandbox" };
  assert.deepEqual(await check({ host: "10.0.0.1", port: 80 }), closed);
  assert.deepEqual(asked, []);
  const open = connectionCheck({ isOpen: async (host) => host !== "10.0.0.1", running: () => [], judge: undefined, remember: () => {} });
  assert.deepEqual([await open({ host: "x.org", port: 443 }), await open({ host: "10.0.0.1", port: 443 })], [true, closed]);
});

test("the reviewer sees the address in its plain form and the commands as they are", async () => {
  const { check, asked } = setup(() => ({ allow: true }));
  await check({ host: "134744072", port: 53 });
  await check({ host: "[2001:db8::1]", port: 443 });
  assert.deepEqual(asked, ["8.8.8.8:53 python3 a.py", "[2001:db8::1]:443 python3 a.py"]);
  assert.equal(question("x.org:443", ["a\nb"]), ": 'sandbox: the command below is running and asks to connect to x.org:443'\na\nb");
  assert.match(question("x'; rm:1", ["a", "b"]), /^: 'sandbox: one of the 2 commands below is running and asks to connect to x; rm:1'\na\n\nb$/);
});

test("where the settings close the internet, nobody is asked and the model is told", async () => {
  const told: string[] = [];
  let closed = true;
  const check = connectionCheck({ closed: () => closed, isOpen: async () => true, running: () => [{ id: "a", command: "x" }], judge: undefined, remember: () => {}, refused: (id, reason) => void told.push(`${id} ${reason}`) });
  assert.deepEqual(await check({ host: "x.org", port: 443 }), { allow: false, reason: "the user's settings limit the sandbox to listed sites, and x.org is not one" });
  assert.equal(told.length, 1);
  closed = false;
  assert.equal(await check({ host: "x.org", port: 443 }), true, "a change counts at once");
});

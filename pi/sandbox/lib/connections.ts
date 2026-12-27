/**
 * Decides about a connection from inside the sandbox to a site that is on no list. A command's text does not show what a
 * script sends and where, so a reviewer is asked when the connection is made: once per site and command.
 */
import { plainHost } from "./policy.ts";

export interface Running {
    /** By which the network filter knows the command's own list of sites. */
    id: string;
    command: string;
}
export type Verdict = { allow: true } | { allow: false; reason: string };
/** Asked with `host:port` and the commands that run now: the filter does not say which of them it is. */
export type Judge = (site: string, commands: readonly string[]) => Promise<Verdict>;

interface Parts {
    /** Whether the settings now limit commands to the lists. */
    closed?(): boolean;
    /** Whether the address may be reached at all: neither the local network nor this machine. */
    isOpen(host: string): Promise<boolean>;
    running(): readonly Running[];
    /** Without one, every address that may be reached is. */
    judge: Judge | undefined;
    /** Put an approved site on the list of a command. */
    remember(id: string, site: string): void;
    /** Note a refusal, so that the model learns of it: many programs hide the reason. */
    refused?(id: string, reason: string): void;
}

export function connectionCheck({ closed, isOpen, running, judge, remember, refused }: Parts) {
    const asked = new Map<string, Promise<Verdict>>();
    return async ({
        host,
        port,
    }: {
        host: string;
        port?: number | undefined;
    }): Promise<boolean | { allow: false; reason: string }> => {
        if (!(await isOpen(host)))
            return { allow: false, reason: "the local network and this machine are closed to the sandbox" };
        const now = running();
        // Which command it was, nobody knows when several are running.
        const tell = (reason: string) =>
            now.forEach(({ id }) =>
                refused?.(
                    id,
                    now.length === 1 ?
                        reason
                    :   `${reason} (${now.length} commands were running, so it may have been another one)`
                )
            );
        if (closed?.()) {
            const reason = `the user's settings limit the sandbox to listed sites, and ${host} is not one`;
            tell(reason);
            return { allow: false, reason };
        }
        if (!judge) return true;
        const plain = plainHost(host);
        const site = `${plain?.includes(":") ? `[${plain}]` : plain}:${port}`;
        const key = [site, ...now.map((r) => r.id).sort()].join("\n");
        let answer = asked.get(key);
        if (!answer) {
            answer = judge(
                site,
                now.map((r) => r.command)
            );
            asked.set(key, answer);
        }
        try {
            const verdict = await answer;
            if (!verdict.allow) {
                tell(verdict.reason);
                return verdict;
            }
        } catch (e) {
            asked.delete(key); // no judgement: the next connection asks again
            const reason = `nobody could judge a connection to ${site}: ${e instanceof Error ? e.message : String(e)}`;
            tell(reason);
            return { allow: false, reason };
        }
        for (const { id } of now) remember(id, site);
        return true;
    };
}

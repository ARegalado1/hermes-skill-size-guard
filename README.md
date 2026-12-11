# skill-size-guard

A Hermes Agent plugin that keeps skill lessons from being lost to the skill file size limit.

## The problem

Hermes refuses any `skill_manage` write that would leave a skill file (SKILL.md or a supporting file) over 100,000 characters. A refused call is atomic: every operation in it rolls back. What happens next is up to the model, and usually it is one of these:

- it retries with the lesson shortened to fit, so detail is dropped;
- it gives up, so the lesson is gone;
- it was the background review that runs after a reply, so the refused text was never stored anywhere.

Skills that collect lessons every day reach the limit in weeks, and from then on lessons are lost without anyone seeing it.

## What it does

One `transform_tool_result` hook on `skill_manage`. It fires for foreground turns and for the background review alike.

- **Refused for size.** The call's full arguments are appended to `$HERMES_HOME/skill_size_guard/refused.jsonl`, with time, session id, skill names and the refusal. The tool result gets a `skill_size_guard` field telling the agent:
  - nothing in the call was saved;
  - where the full text is kept, with its entry id;
  - to save the lesson word for word in a topic file of the same skill that has room, or in a new `references/<topic>.md`, and to re-send the other operations;
  - which of that skill's `references/*.md` files are still under 60,000 characters.
- **Saved, but the file is getting large.** When a write leaves a file at or over 60,000 characters, the result gets a one-line note to send new lessons on that topic to a topic file, or to split the file.

It never changes the `error` text, never blocks or approves a call, and fails open: any internal error leaves the result exactly as Hermes returned it.

Example result after a refused save:

```json
{
  "success": false,
  "error": "operations[0] (patch on 'my-skill') failed: references/big.md content is 100,026 characters (limit: 100,000). ...",
  "skill_size_guard": "Refused for size: references/big.md would be 100,026 characters (limit 100,000 per file). None of this call's operations were saved (the batch is atomic). The full text of every operation is kept in /home/me/.hermes/skill_size_guard/refused.jsonl (entry 11d4f1908f65). Do not shorten or drop the lesson. Retry now: ... Topic files under 60,000 characters: my-skill: references/room.md (29)."
}
```

## Install

```bash
hermes plugins install https://github.com/ARegalado1/hermes-skill-size-guard
hermes plugins enable skill-size-guard
```

The hook is active in the running gateway as soon as the plugin is enabled.

## Configuration

- `SKILL_SIZE_GUARD_WARN_AT`: optional environment variable, the warning size in characters (default `60000`).

## Reading the journal

Each line of `refused.jsonl` is one refused call:

```bash
python -c "import json,sys; [print(r['at'], r['skills'], r['file'], r['size']) for r in map(json.loads, open(sys.argv[1], encoding='utf-8'))]" ~/.hermes/skill_size_guard/refused.jsonl
```

Before treating a refused lesson as lost, check whether the agent saved it on its retry. The journal holds the text either way.

## Disclosure

- **Writes** only `$HERMES_HOME/skill_size_guard/refused.jsonl`. The journal holds the full text of refused skill writes, so treat it like your skill files.
- **Reads** the sizes of the skill files a `skill_manage` call touched and of that skill's `references/*.md`. It finds skills through Hermes's public skill catalog helpers (`tools.skills_tool`).
- No network calls, no shell commands, no background processes, no credentials, no telemetry.
- It depends on the wording of Hermes's size refusal (`<file> content is N characters (limit: N)`). If a Hermes release changes that wording, the plugin stops matching and does nothing; it does not break saves. `tests/` covers the matcher.

## Tests

```bash
python -m pytest tests -q
```

Tested on Hermes Agent 1.0.0 on Windows, including a live refusal and a refusal made through the background review's dispatch path.

## License

MIT

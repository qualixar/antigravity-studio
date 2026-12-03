# Automating the studio (n8n, Make, Zapier, shell scripts)

Every studio tool is a command: `agstudio <command> ... --json`. The command prints exactly one JSON object on
standard output and exits. That is all an automation tool needs. The studio runs on the same computer as the
automation tool, because it works on files in a project folder.

## The contract

- **Success:** `{"ok": true, ...}` plus the result fields (paths, SHA-256 values, counts).
- **Failure:** `{"ok": false, "error_class": "...", "code": "...", "message": "...", "action": "...", "fix": {...}, "retry_after_sec": null}`.

The exit code is non-zero on failure, but read the JSON for the decision: `ok` says what happened, `error_class`
says who acts next, and `fix` says what to do.

| `error_class` | What your workflow should do |
|---|---|
| `RETRYABLE` | Wait `retry_after_sec` (or 30 s), then run the same command again. |
| `FIX_INPUT` | Stop and show `message` and `action`; a value or file is wrong. |
| `QUOTA` | Stop. A daily limit, billing or your project's spend cap was reached. |
| `AUTH` | Stop and ask a person to run `agstudio connect google`. |
| `POLICY` | Rewrite the prompt or pick another input; Google's safety check blocked it. |
| `CHALLENGE` | Stop and notify a person. Google wants them to confirm it is them. Never retry. |
| `UI_CHANGED` | Stop and notify; the Flow page changed. Update the studio. |
| `INTERNAL` | Stop and report it. |

Keys never appear in the output. Do not pass an API key on the command line from a workflow; set
`GOOGLE_API_KEY` in the environment of the process or connect it once with `agstudio connect google`.

## n8n: Execute Command node

Add an **Execute Command** node and set the command (use the full path to `agstudio` if n8n runs as a service,
for example the output of `which agstudio`):

```text
agstudio review-page --project-dir "/data/projects/{{ $json.project }}" --json
```

The node returns the text in `stdout`. Add a **Code** node after it to parse it and branch:

```javascript
const out = JSON.parse($input.first().json.stdout);
return [{ json: out }];
```

Then an **IF** node on `{{ $json.ok }}`. On the false branch, add a **Switch** node on `{{ $json.error_class }}` with
the cases from the table above: send `RETRYABLE` to a **Wait** node (`{{ $json.retry_after_sec || 30 }}` seconds)
and then back to the command, and send `CHALLENGE`, `AUTH` and `QUOTA` to a notification (email or chat) with
`{{ $json.message }}` and `{{ $json.action }}`.

n8n's Execute Command node treats a non-zero exit code as a node error. If you want to branch on the JSON
yourself, end the command with `|| true`, or turn on **Continue On Fail** for the node.

## Make and Zapier

Neither tool can run commands on your computer by itself. Run a small local webhook runner (or n8n, above) that
executes one `agstudio ... --json` command per request and returns the JSON. Then:

- **Make:** use an HTTP module to call the runner, then a **Router** with a filter on `ok` and a second filter on
  `error_class` for the failure paths.
- **Zapier:** use **Webhooks by Zapier** to call the runner, then **Paths** (or a **Filter**) on `ok`; route
  `RETRYABLE` to **Delay** and then repeat, and route the rest to a message.

The idea is the same everywhere: run the command, parse `ok`, and let `error_class` decide whether to wait, stop
or ask a person.

## Shell script example

```bash
#!/bin/sh
set -u
result=$(agstudio package youtube --project-dir "$1" --title "$2" --json)
if [ "$(printf '%s' "$result" | python3 -c 'import json,sys; print(json.load(sys.stdin)["ok"])')" != "True" ]; then
  printf '%s\n' "$result" >&2
  exit 1
fi
printf '%s\n' "$result"
```

## Things to know

- Run one studio command per project at a time, so two steps never write the same files together.
- Steps that need a person (approvals, Google challenges, the Generate button in assisted Flow mode) cannot be
  automated by design. Make your workflow wait for them instead of trying to skip them.
- The list of every command and its options is in [cli.md](cli.md).

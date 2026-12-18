# Command line

Run `charmer --help` for the top level. Use `-h` or `--help` after a
command or subcommand for its syntax. `charmer --version` prints the
installed version. In the forms below, replace uppercase words with your
values. Brackets mean optional; `|` separates alternatives. Don't type
the brackets or the bars.

## Launch

```text
charmer [--line] [--no-color] [--profile NAME] [-r [SESSION] | -c]
        [--fork] [--print-launch] [-- CLAUDE_ARGS...]
charmer [--line] [--no-color] direct [MODEL[:EFFORT]]
        [--no-subagents] [--print-launch] [-- CLAUDE_ARGS...]
```

| Option | Meaning |
|---|---|
| No arguments | Open the card in the current project |
| `--profile NAME` | Launch a named profile, or follow it from this resume or fork onward |
| `-r` | Open Sessions and choose a session |
| `-r SESSION` | Resume by ID, unique ID prefix of at least six characters, exact title or Claude Code session ID |
| `-c` | Continue the last session used in this folder |
| `--fork` | With `-r` or `-c`, copy the conversation into a new session. Run outside Claude Code. |
| `direct` | Pick a lead, or give a model key and optional effort. No `cm-*` agents. |
| `--no-subagents` | With `direct`, also turn off native agents and workflows |
| `--print-launch` | Print the project folder, planned command and notes without starting a session |
| `--line` | Use plain prompts instead of the full screen. Also available as `CHARMER_LINE=1`. |
| `--no-color` | Suppress color on the full screen. A nonempty `NO_COLOR` also works. |
| `--` | End charmer arguments and pass the rest to Claude Code |

Use `--line` and `--no-color` **before** a subcommand. With piped input,
redirected output or Claude Code's `-p` or `--print`, specify a target:
`--profile NAME`, `direct MODEL`, `-r SESSION` or `-c`. The card won't
open. See [session examples](sessions.md#start-a-session).

charmer reserves these Claude Code arguments. Don't pass them after `--`:

```text
--model --effort --agent --agents --session-id --resume --fork-session
--session-began-as-copy --name --settings --disallowedTools --disallowed-tools
--plugin-dir --plugin-url --fallback-model --continue --disable-slash-commands
--autocompact --system-prompt-snapshot --system-prompt --append-system-prompt
--append-system-prompt-file -c -n… -r…
```

The launch preview includes arguments after `--`. Keep private prompts
out of previews you plan to share.

## Profiles

```text
charmer profile list [--json]
charmer profile show [NAME] [--json]
charmer profile copy SRC DST
charmer profile set NAME SLOT=VALUE [SLOT=VALUE ...]
charmer profile rename SRC DST
charmer profile rm NAME [--yes]
charmer profile default [NAME]
```

`list` includes built-ins and your own profiles. `show` prints the saved
profile as JSON, not the lineup after checking connections. Without a
name it uses the effective default. `default` prints that name or saves
the name you give it. `copy` requires a new name.

`set` edits an existing profile. On a built-in it saves a personal copy
**under the same name**. Removing that copy reveals the original.
Only your own profiles can be renamed or removed.

| Assignment | Values |
|---|---|
| `lead=` | `MODEL` or `MODEL:EFFORT`; a lead can also use `:ultracode` |
| `ROLE=` | Same except `ultracode`. Use a [role name](models-and-profiles.md#agent-roles) with or without `cm-`. An empty value removes the role. |
| `explore=` | `native`, `replace` or `off` |
| `plan=` | `native` or `off` |
| `general_purpose=` | `on` or `off` |
| `workflows=` | `native` or `off` |
| `compact_percent=` | Whole number from 60 to 95 |

For the lead or a role, separate preferences with commas and no spaces,
for example `lead=opus:high,astra:high`. See [preference lists](models-and-profiles.md#preference-lists).

## Sessions

```text
charmer sessions list [--here] [--json]
charmer sessions show SESSION [--json]
charmer sessions rename SESSION TITLE
charmer sessions forget SESSION [SESSION ...] [--yes]
charmer sessions forget --ended [--older-than DAYS] [--yes]
```

`list` sorts by most recently used first. `--here` limits it to this
folder. `show` prints the session record and whether it's running.
Use the [same IDs or titles as for resume](sessions.md#resume-or-fork).
Quote a title containing spaces.

`forget` removes charmer's records and generated files, not transcripts.
Use individual sessions **or** `--ended`, not both. `--ended` alone
selects all stopped sessions. `--older-than` limits this to sessions
last used more than a given number of days ago, such as `30` or `30d`.

Inside Claude Code, use `/cm`, `/cm show`, `/cm profile NAME`,
`/cm set ROLE=MODEL[:EFFORT]` or `/cm unset ROLE`. See [what changes
now and what waits for resume](sessions.md#change-the-lineup-with-cm).

## Providers

```text
charmer providers list [--json]
charmer providers sign-in claude|chatgpt [--no-browser]
charmer providers sign-out claude|chatgpt [--yes]
charmer providers use ID account|key
charmer providers set-key ID [--from-file FILE]
charmer providers rm-key ID [--yes]
charmer providers test ID
charmer providers add ID --kind anthropic|openai --url URL
        [--name TEXT] [--key-name NAME] [--family FAMILY]
charmer providers rm ID [--yes]
```

- `list` shows IDs and connection types. `test` asks for a provider's
  model list. It doesn't send a chat prompt. A public list or a provider
  without a list can't establish that your key works.
- `sign-in` and `sign-out` use **account names**. `--no-browser` leaves
  opening the browser to you. Sign-out disconnects all sign-ins for that
  type. See [accounts](providers.md#accounts).
- `use` takes the **provider ID** `anthropic` or `openai`. It switches
  between account and API key billing without deleting either credential.
- `set-key` reads a hidden value or a file containing one value. Never
  pass the value as an argument. `rm-key` deletes the named provider's
  entry from the key file. Both actions and sign-in and sign-out require
  a terminal outside Claude Code.
- `add` registers a provider. Give a base URL, API type, optional display
  name and model family. `--key-name` names an entry in the key file,
  not the secret. Only `openai` supports keyless use. See [endpoint
  rules](providers.md#your-own-server).
- `rm` removes your provider, not its key. Remove its models first.

## Models

```text
charmer models list [--json]
charmer models new
charmer models refresh
charmer models add PROVIDER ID [--as KEY] [--name TEXT] [--context N]
        [--efforts A,B] [--default-effort E]
charmer models rm KEY [--yes]
```

`list` shows model keys, names, input limits, effort choices and readiness.
`new` prints provider, ID and name for newly detected models. `refresh`
checks model lists, signed catalog updates and charmer releases now,
even if the daily check is off.

`add` needs the provider ID and its exact model ID. `--as` sets the short
key you use in charmer. `--name` is the display name. `--context` is the
input limit in tokens. Separate effort names with commas, without spaces.
The default must be one of those levels. Check [how missing values are
chosen](models-and-profiles.md#add-a-model). `rm` takes your short key;
you can't remove a built-in model.

## Gateway

```text
charmer gateway status [--json]
charmer gateway start
charmer gateway stop [--yes]
charmer gateway restart [--new-token] [--yes]
charmer gateway logs [-n N]
charmer gateway run
```

`status` checks the local gateway. `start` starts it if needed. `stop`
and `restart` ask before interrupting running sessions. `--new-token`
replaces the gateway token, not provider credentials. `logs` prints the
last N lines (default 50). `run` stays in the foreground for [your own
service manager](gateway.md#optional-run-under-a-service-manager).

## Installation and health

```text
charmer claude [--from FILE] [--yes]
charmer doctor [--json]
charmer update [--check] [--from-dir DIR] [--yes]
charmer update --rollback [--yes]
charmer uninstall [--keep-credentials] [--yes]
```

- `claude` gets or checks charmer's own Claude Code executable. `--from`
  supplies a local file. It doesn't open Claude Code.
- `doctor` reports problems and next steps. See [troubleshooting](troubleshooting.md).
- `update` offers a newer release. `--check` only checks availability.
  `--from-dir` reads release files locally. `--rollback` switches to
  the previous version and can't be combined with those two options.
  See [updates](update.md).
- `uninstall` removes the program and setup. `--keep-credentials` skips
  the separate credential deletion question. [What stays](install.md#uninstall).

## Prompts and exit status

`--yes` accepts the action only where listed. It doesn't accept account
terms or delete credentials during uninstall. In a prompt such as
`[y/N]`, the uppercase letter is the default for Enter. When input isn't
a terminal, don't rely on prompts. Use `--yes` only after checking what
will happen.

Results go to standard output. Questions, progress and errors go to
standard error. Exit codes: **0** for success, **1** for an error or
refusal, **2** for command syntax errors and **130** for interruption.
Doctor returns 0 for ready or attention and 1 for blocked.

## JSON output

A command with `--json` writes one JSON document. The outer `version`
is **1**, not the charmer release or a session record version. Read
fields by name. For example, before you've started any sessions:

```console
$ charmer sessions list --json
{"version": 1, "sessions": []}
```

| Command with `--json` | Other top-level fields |
|---|---|
| `profile list` | `profiles`: array of names |
| `profile show` | `profile`: one profile object |
| `sessions list` | `sessions`: array of session objects |
| `sessions show` | `session`: one session object |
| `providers list` | `providers`: map from ID to `name` and `connection` (`account`, `key`, `keyless` or null) |
| `models list` | `models`: map from short key to model object |
| `gateway status` | `gateway`: status object |
| `doctor` | `status` (`ready`, `attention`, `blocked`) and `checks` (array) |

**Profile:** `lead` and the values in `agents` are strings or arrays of
strings. Agent keys include `cm-`. Optional fields include `description`,
`seed` (true on built-ins), `explore`, `plan`, `general_purpose`,
`workflows` and `compact_percent`.

**Session:** `version` (5), `id`, `runtime_id` (Claude Code's ID), `cwd`,
`title`, `created`, `last_used`, `running`, `forked_from`, `no_subagents`,
`epoch` (launch count), `generation` (lineup number), `lead` (saved
model switch or null), `profile` and `lineup`. A named `profile` has a
null `lineup`; a session with its own lineup has a null `profile`.
`title` and `forked_from` can be null. Times are UTC strings.

**Model:** `key`, `provider`, `wire` (provider model ID), `name`, `family`,
`context` (tokens), `efforts` (array), `default_effort` (string or null)
and the booleans `lead`, `floating` and `ready`.

**Gateway:** `state` (`stopped`, `running`, `foreign port` or `charmer 2
gateway`), `endpoint`, `pid`, `version`, `served` (count) and
`restart_pending` (reason or null). PID and version can be null.

**Doctor check:** `id`, `area`, `level` (`ok`, `info`, `attention` or
`block`), `text` and `fix` (string or null). A blocked diagnosis still
returns a report. For a command that fails after parsing, look instead
for `error` and `fix` alongside `version`. Usage errors print help text,
not JSON.

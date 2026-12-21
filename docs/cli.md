# Commands and sessions

Use `charmer --help` or append `--help` to any command. On screen, **?**
shows keys and **/** filters lists. The full screen needs at least 80×24.
Use `--line` (`CHARMER_LINE=1`) for plain prompts after setup, or `--no-color`
(`NO_COLOR=1`) for monochrome. Put either flag before the subcommand.

## Launch

```text
charmer [--profile NAME] [-r [SESSION] | -c] [--fork] [--print-launch] [-- ARGS...]
charmer direct [MODEL[:EFFORT]] [--no-subagents] [--print-launch] [-- ARGS...]
```

`charmer` opens the card. **Ready** can still show news, such as new models.
**Attention** means that starting now wouldn't give you what you set up;
**Blocked** means that it can't start. The line above the keys says why.

`charmer --profile balanced` launches immediately.
`direct` opens a picker; `charmer direct astra:high` skips it. Add
`--no-subagents` to disable Claude Code's own agents and workflows too.

Pass Claude Code arguments after `--`, for example
`charmer --profile balanced -- -p "What does this project do?"`. Print mode
skips folder trust. For `-p`, pipes or redirected output, specify a profile,
model or session. Don't override models, effort, agents, settings, session
identity, plugins or system prompts after `--`. With a non-Claude model,
`-p` can print a `[claude-code:unrecognized_model]` line on stderr; ignore it.

`--print-launch` previews the folder and command without starting a session
or testing provider access. Previews include any prompt after `--`.

## Sessions

| To | Run |
|---|---|
| Choose a session from any project | `charmer -r` |
| Continue the most recent one in this folder | `charmer -c` |
| Resume a session by title | `charmer -r "Fix tests"` |
| Follow a different profile from now on | `charmer -r SESSION --profile work` |
| Branch the conversation without changing the original | `charmer -r SESSION --fork` |

Use a full ID or Claude Code's current session ID, a unique prefix of at
least six characters of either, or an exact title; `--resume` and
`--continue` work too.
Exit before resuming. Resume returns to the original folder and rereads the
profile. You can fork a running session from another terminal with `-r` or
`-c`. Forks **share project files**.

```text
charmer sessions list [--here] [--json]
charmer sessions show SESSION [--json]
charmer sessions rename SESSION TITLE
charmer sessions forget SESSION... [--yes]
charmer sessions forget --ended [--older-than DAYS] [--yes]
```

In Sessions (**s**), **Space** limits the list to this folder, **v** shows
both IDs and **e** changes the next lineup: a profile, the lead or one
agent. Choosing a profile (`--profile`, `/cm profile`, Sessions **e**) for
a session started with `--no-subagents` turns Claude Code's own agents and
workflows back on from the next resume. Records never expire. **x** or
`forget` removes charmer's record and generated files, **not** the Claude
Code conversation. `--ended` means all stopped sessions; `--older-than 30d`
limits that to those last used more than 30 days ago.

### Inside Claude Code

| Request | Effect |
|---|---|
| `/cm` or `/cm show` | Show the lineup, reviewers and pending choices |
| `/cm set implementer=sol:xhigh` | Change an agent's model and effort |
| `/cm unset implementer` | Remove an agent |
| `/cm set lead=astra-6.2:high` | Change the lead at next resume |
| `/cm profile balanced` | Follow a named profile again |

`set` and `unset` give this session its own lineup without editing a profile.
When prompted, **run `/reload-plugins` and start fresh agents**. Older agents
keep their model. Lead changes made with `/cm`, window size, native agents
and workflows wait for resume. New connections can also require a resume.

To switch leads **now**, open `/model` and **press `s`** for this session.
charmer remembers the choice while available. Enter also changes the model
for plain `claude`. To undo that, restore your previous `model` in
`~/.claude/settings.json` or remove the added field.

The picker offers connected leads that fit the session window. For a smaller
model, resume with another profile. The window is the smaller of the lead's
input limit and **Window ceiling** (200,000–800,000; default 800,000).
Compaction reserves output space: at 90% of an 800,000 window the trigger
is 702,000. Smaller agents use the 200,000-token setting; a model below
that limit can still overflow. A `[1m]` label doesn't increase its limit.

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

`default` prints or sets the preferred profile. `show` without a name uses
the effective default. `set` on a built-in saves a personal copy under that
name. Only personal profiles can be renamed or removed. Removing the copy
reveals the built-in. A new name also applies to the default and to the
sessions that use the profile; sessions of a removed one keep its lineup.

Use `lead=` or a [role](providers.md#profiles) with `MODEL[:EFFORT]` or a
comma-separated list. `reviewer=` clears that role. Other assignments:

| Slot | Choices | Default when omitted |
|---|---|---|
| `explore` | `native`, `replace`, `off` | Replace Explore if `cm-explorer` is available |
| `plan` | `native`, `off` | `native` |
| `general_purpose` | `on`, `off` | Off when any `cm-*` agent is available |
| `workflows` | `native`, `off` | `native`; untyped agents use the lead |
| `compact_percent` | 60–95 | Settings, initially 90 |

## Providers and models

```text
charmer providers list [--json]
charmer providers sign-in claude|chatgpt [--no-browser]
charmer providers sign-out claude|chatgpt [--yes]
charmer providers use anthropic|openai account|key
charmer providers set-key ID [--from-file FILE]
charmer providers rm-key ID [--yes]
charmer providers test ID
charmer providers add ID --kind anthropic|openai --url URL
        [--name TEXT] [--key-name NAME] [--family FAMILY]
charmer providers rm ID [--yes]

charmer models list [--json]
charmer models refresh
charmer models new
charmer models add PROVIDER ID [--as KEY] [--name TEXT] [--context TOKENS]
        [--efforts A,B] [--default-effort E]
charmer models rm KEY [--yes]
```

Use [provider IDs](providers.md#api-keys) in commands, account names for
sign-in and sign-out. `models add` takes the provider's ID for the model;
`--as` gives it a short key. Use that key everywhere else.

## Gateway

```text
charmer gateway status [--json]
charmer gateway start [--yes]
charmer gateway stop [--yes]
charmer gateway restart [--new-token] [--yes]
charmer gateway logs [-n N]
charmer gateway run
```

One gateway serves all sessions. It starts on demand and can stay running
after exit. Press **h**, then **g** for controls. Stop or restart **between
turns**. On `start`, `stop` and `restart`, `--yes` allows stopping a 2.x
gateway without asking. On `stop` and `restart` it also allows interrupting
sessions. A later request can start the gateway again.

`--new-token` invalidates the old local token, not provider keys. Resume
sessions still using it. `logs` shows the last 50 lines by default.
[Keep logs private](security.md#private-files).

A fresh install saves the first free port in 18317–18336. In Settings (**o**)
choose a different port (1024–65535) or set **Proxy** to `scheme://host:port`
(`http`, `https`, `socks5`, `socks5h`; no credentials). The gateway doesn't
inherit shell proxies. A new proxy applies as soon as you save. After a new
port, restart the gateway and resume sessions using the old one.
Keep `127.0.0.1,localhost,::1` in your proxy bypass list.

### Optional service

Stop the on-demand gateway first. `charmer gateway run` stays in the
foreground. Use one user service, not a system daemon. Manage restarts and
logs through that service and unload it before uninstalling or returning to
2.6.1. Example systemd unit, `~/.config/systemd/user/charmer-local.service`:

```ini
[Service]
ExecStart=%h/.local/bin/charmer gateway run
Restart=on-failure
RestartSec=5
UMask=0077

[Install]
WantedBy=default.target
```

For launchd, `~/Library/LaunchAgents/local.charmer.gateway.plist` (replace
`/Users/you` with your absolute home path):

```xml
<plist version="1.0">
<dict>
  <key>Label</key><string>local.charmer.gateway</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/you/.local/bin/charmer</string>
    <string>gateway</string>
    <string>run</string>
  </array>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
```

## Installation and health

```text
charmer --version
charmer claude [--from FILE] [--yes]
charmer doctor [--json]
charmer update [--check] [--from-dir DIR] [--yes]
charmer update --rollback [--yes]
charmer uninstall [--keep-credentials] [--yes]
```

`claude` gets or verifies the executable without launching it. See
[installation and updates](update.md) before changing versions. `--yes`
accepts the named action, never account terms or the separate question
about deleting credentials on uninstall.

## JSON output

Changes print a confirmation. `--json` on the commands below writes one
object to stdout. Before the first launch, `charmer sessions list --json`
returns `{"version": 1, "sessions": []}`. A failure can return `error` and
`fix` instead of the result. Syntax errors aren't JSON.

Prompts, progress and errors go to stderr. Exit codes: 0 success, 1 error,
refusal or blocked diagnosis, 2 syntax error, 130 interruption.

| Command | Fields besides `version` |
|---|---|
| `profile list` | `profiles`: array of names |
| `profile show` | `profile`: `lead`, `agents` (role to model choice), optional `description`, `seed` and [options](#profiles). Choices are strings or arrays. |
| `providers list` | `providers`: ID to `name` and `connection` (`account`, `key`, `keyless` or null) |
| `models list` | `models`: key to `key`, `provider`, `wire` (provider ID), `name`, `family`, `context`, `efforts` (array), `default_effort` or null, `lead`, `floating`, `ready` (booleans) |
| `sessions list` / `sessions show` | `sessions` (array, newest first) / `session` (one record) |
| `gateway status` | `gateway`: `state`, `endpoint`, `served` (names, not unique models), nullable `pid`, `version`, `restart_pending` (reason) |
| `doctor` | `status` (`ready`, `attention`, `blocked`), `checks` (array of `id`, `area`, `level`, `text`, nullable `fix`). Levels: `ok`, `info`, `attention`, `block`. |

A session has `version` (5), `id`, `runtime_id` (Claude Code), `cwd`, `running`,
`created` and `last_used` (UTC), `epoch` (launch count), `generation` (lineup
number), `no_subagents` and nullable `title`, `forked_from`, `lead` (saved
switch). Exactly one of `profile` (name) and `lineup` (profile object) is set.

## Troubleshooting

Run `charmer doctor` in the project. Follow the first blocking fix, then
check again. An attention finding needn't prevent launch.

| Symptom | Next step |
|---|---|
| Wrong version or command not found | Put `~/.local/bin` first on [your path](update.md#install). |
| Download fails | Check connection, proxy, `SSL_CERT_FILE` and `SSL_CERT_DIR`. For a bad signature or hash, stop and [verify fresh files](security.md#verify-a-release). |
| Connected but blocked | Use **d** for a connected lead. For your own server, [add a model](providers.md#your-own-server) first. |
| Provider 401 or 403 | Check account vs key and the plan, then reconnect. Claude Code retries a refusal for about four minutes, also inside agents; press **Esc** to stop. |
| Provider 402 or 429 | Check billing (402) or wait for the rate limit to reset (429). |
| No agents or `/cm` | Exit and repeat [folder trust](../README.md#first-run). Starting without the added folder skips both. |
| Project agent name conflict | Rename the conflicting `cm-*` agent under the project's `.claude/agents/`. |
| Settings override charmer | Check credentials, base URL, `apiKeyHelper` and `disableAllHooks` in `~/.claude/settings.json`. Ask your administrator about managed policy. |
| A session lost its lead or profile | Resume with `charmer -r SESSION --profile NAME`. Restore the original project path if it moved. |
| Port taken | Pick a free port in Settings. Don't stop an unidentified program. |
| Gateway 401 or stale models | Restart between turns. Use `--new-token` if Doctor reports an invalid or missing token. |
| Repeated gateway exits | Check `charmer gateway logs -n 20`, fix the cause, then run `charmer gateway start`. Automatic starts stop after three in ten minutes. |

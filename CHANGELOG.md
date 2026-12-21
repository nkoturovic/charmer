# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions: [SemVer](https://semver.org/). Earlier
releases: [2.6.1 changelog](https://github.com/nkoturovic/charmer/blob/v2.6.1/CHANGELOG.md).

## [3.1.1] — 2026-12-21

### Changed
- Full-screen views and dialogs now have a clean outer margin on all sides (two columns left and right, one row top
  and bottom) so text never crowds the terminal edge; Card Help fits without scrolling at 80×24 and inline form
  errors no longer clip on narrow settings labels.
- Updated the bundled CLIProxyAPI gateway from `8.1.31` to `8.1.35` (adds ML-DSA ClientHello support for newer Claude
  Code builds and drops the upstreamed Codex cloaking header patch).

### Fixed
- Reset the incremental UTF-8 key decoder after invalid bytes or non-text keys so a malformed byte never poisons
  subsequent keystrokes.
- Sort discovered model effort levels canonically before choosing a default effort when `high` is absent.
- Omit the `charmer providers set-key` hint when refreshing a keyless server returns HTTP 401 or 403.
- Guard `charmer gateway status` against a missing `gateway.json` while the gateway is running.

### Going back
charmer keeps one earlier version. If you update from 3.1.0, `charmer update --rollback` then returns to 3.1.0, and
the version kept until now is removed.

## [3.1.0] — 2026-12-21

### Added
- Billing labels (`sub`, `plan`, `local`, `api`) next to provider names on the launch card, in session details and in
  model pickers; own providers can declare `"billing": "plan"` or `"api"`.
- Provider details (**c**, then **Enter**) now show the name of the key a provider uses (`Key name:`), and the API
  address also for Anthropic and OpenAI when they use an API key. Model details show the model family (`Family:`).

### Changed
- Session details (**s**, then **v**) now open full-width so lineup rows do not wrap.
- Pinned Claude Code `2.1.353` (fixes sessions after the starting folder is renamed or removed and prevents attached
  images and files from being dropped in long gateway sessions).

### Fixed
- Choosing a named profile for a session started with `--no-subagents` now turns Claude Code's own agents and
  workflows back on from the next resume wherever you choose it: `/cm profile NAME`, Sessions **e**, and the profile
  offered when a session's previous lead is unavailable (`charmer -r SESSION --profile NAME` already did). After
  `/cm profile NAME` in such a session, `/cm set` and `/cm unset` for an agent are saved for the next resume.
- Provider connection tests now use the same check from the command line and the Providers screen, with accurate
  guidance for signed-in accounts and servers that need no key.
- Effort names for added models now sort from `low` to `max` instead of alphabetically.

### Going back
charmer keeps one earlier version. If you update from 3.0.1, `charmer update --rollback` then returns to 3.0.1, and
the version kept until now (3.0.0 or 2.6.1) is removed.

## [3.0.1] — 2026-12-18

### Added
- In Sessions (**s**), **e** can change a session's lead, also for a direct session.

### Fixed
- `charmer --resume ID`, the command Claude Code prints on exit, works again; so do `--continue` and a prefix of
  Claude Code's session ID.
- An update from 2.6.1 no longer keeps a built-in profile you never edited because 2.6.1 had no record of it. If
  3.0.0 kept one (**p** shows it as yours), `charmer profile rm NAME` brings the built-in back.
- The import notice says that `charmer profile rm NAME` deletes your copy.
- Removing your copy of a built-in profile no longer clears it as the default.
- Sessions no longer show Claude Code's warning that claude.ai connectors are disabled.
- A disabled provider is listed as disabled, with a fix that works. An unknown agent name points to the list of roles.

### Going back
charmer keeps one earlier version. If you update from 3.0.0, `charmer update --rollback` then returns to 3.0.0,
no longer to 2.6.1.

## [3.0.0] — 2026-12-18

A rewrite: the same job as 2.6.1 in under 6,000 lines instead of 127,000.

### Added
- GPT-6.3 Astra, DeepSeek Flash (`deepseek-flash`), Muse Ember 1.1, Qwen 4 Max, and Mistral as a provider (Mistral 5
  Large, Flash, Nano). Several OpenRouter lines follow OpenRouter's `-latest` names.
- New models without a release: a daily check of your providers' model lists, `charmer models new` and
  `charmer models add PROVIDER ID`; signed catalog updates between releases.
- A new full-screen interface: a launch card and screens for profiles, sessions, providers and models, doctor and
  settings. Every question is yes/no; removals start on Cancel. `?` shows the keys, `/` filters, `--line` gives plain
  prompts.
- `--json` (with a `version` field) on every list, show and status command.

### Changed
- One settings file, `~/.config/charmer/charmer.json`; keys stay in their own file.
- The first run imports 2.6.1's profiles, providers, models and sessions, and never changes 2.6.1's files.
- `/cm` shows or changes the lineup: `/cm profile NAME`, `/cm set ROLE=MODEL[:EFFORT]`, `/cm unset ROLE`.
- The gateway starts when a session needs it. New installations use the first free port from 18317; installations
  coming from 2.6.1 keep 8317.
- Claude Code 2.1.352, CLIProxyAPI 8.1.31 with six patches (was 31), Go 1.27.5, CPython 3.15.3.

### Removed
- The gateway persistence hold, quota display, management API, two-key token rotation, the bundled systemd unit,
  `export`/`import`, `explain`, `usage`, `plan`, `setup`, named bindings, fallback profiles, admission and
  qualification, route approvals, `doctor --repair`, the Nix package and the PowerShell installer (use WSL 2).
- Typed confirmations. `--yes` never deletes keys or sign-ins.

### Going back
`charmer update --rollback` returns to 2.6.1; then, under 2.6.1, `charmer gateway restart` and
`charmer doctor --repair-all`. See [Go back to 2.6.1](docs/update.md#go-back-to-261).

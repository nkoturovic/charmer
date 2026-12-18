# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions
follow [Semantic Versioning](https://semver.org/). Releases up to 2.6.1
are described in the
[2.6.1 changelog](https://github.com/nkoturovic/charmer/blob/v2.6.1/CHANGELOG.md).

## [Unreleased]

charmer 3.0.0 is a rewrite. It does the same job as 2.6.1: it starts
Claude Code with a lead model and `cm-*` agents, each on the model and
effort you chose, across Claude and ChatGPT accounts, API-key providers
and your own endpoints. It is now a small program, about 5,000 lines
instead of 127,000, with fewer commands and fewer files.

### Added

- New models: GPT-6.3 Astra (ChatGPT account or OpenAI key), DeepSeek
  Flash on DeepSeek's moving `deepseek-flash` name, Muse Ember 1.1,
  Mistral as a shipped provider (Mistral 5 Large, Flash and Nano) and
  Qwen 4 Max. Several OpenRouter lines follow OpenRouter's moving
  `-latest` names.
- New models without a release: charmer checks your providers' model
  lists once a day. The card and `charmer models new` show what is new,
  and `charmer models add PROVIDER ID` adds a model in one step.
  The maintainer can also publish a signed catalog update between
  releases, which `charmer models refresh` fetches and checks.
- A redesigned full-screen interface: a launch card, Profiles, Sessions,
  Providers and models, Doctor, Direct and Settings. Every question is a
  yes/no dialog, and destructive steps start on Cancel. Press `?` for
  the keys on any screen and `/` to filter a list. `--line` gives plain
  prompts, and `NO_COLOR` or `--no-color` turns colour off.
- `--json` on every list, show and status command, with a `version`
  field.

### Changed

- One configuration file, `~/.config/charmer/charmer.json`, holds your
  providers, models, profiles and settings. Keys stay in their own file.
- On first use, charmer 3 imports your 2.6.1 profiles, providers, models
  and sessions into its own files. It never changes 2.6.1's files, so
  going back to 2.6.1 keeps working.
- Session folders are rewritten at every launch and resume. `/cm` shows
  or changes the lineup (`/cm profile NAME`, `/cm set ROLE=MODEL[:EFFORT]`,
  `/cm unset ROLE`). Agent changes apply after `/reload-plugins`, and a
  lead change applies at the next resume.
- In `/model`, press `s` to change the model for this session only.
- The gateway starts by itself when a session needs it. Its default port
  for a new installation is the first free one from 18317 to 18336. An
  installation coming from 2.6.1 keeps port 8317.
- Pins: Claude Code 2.1.352, CLIProxyAPI 8.1.31 with six small patches
  (2.6.1 had 31), Go 1.27.5 and CPython 3.15.3 in the bundle.

### Removed

- The gateway persistence hold and `gateway clear-hold`: the gateway
  saves sign-ins atomically, so a stop, restart or update is no longer
  held.
- Quota display, the management API, two-key token rotation (use
  `charmer gateway restart --new-token`), the bundled systemd unit
  (run `charmer gateway run` under your own unit), `export`/`import`,
  `explain`, `usage`, `plan`, `setup`, the named bindings, fallback
  profiles, admission and qualification, route approvals, `doctor
  --repair`, the Nix package and the Windows PowerShell installer (use
  `install.sh` inside WSL 2).
- Typed confirmations. Use the dialogs, or `--yes` where a command offers
  it. `--yes` never deletes keys or sign-ins on uninstall.
- `/cm` verbs other than show, `profile`, `set` and `unset`.

### Going back to 2.6.1

`charmer update --rollback` returns to the 2.6.1 bundle kept beside 3.0.0.
Then run `charmer gateway restart` and `charmer doctor --repair-all` under
2.6.1. Your 2.6.1 files were never changed. See
[docs/update.md](docs/update.md).

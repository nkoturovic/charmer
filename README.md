# charmer

charmer starts Claude Code with a **lead** model for your conversation
and a model and effort for each agent you want to use. For example, Opus
can lead, Sol can write code and Gemini can review it. Or you can use
one model and no agents.

Save those choices as a **profile**. Before you launch, the card shows
which models the profile will use with the accounts, API keys and local
servers you have connected. You can change agents during a conversation
or resume the same conversation with a different profile.

## Install

Run this in an empty directory, in a terminal outside Claude Code, as
your own user. On Windows, use a Linux shell inside WSL 2.

```sh
curl -fsSLO https://github.com/nkoturovic/charmer/releases/latest/download/install.sh && sh install.sh
```

This trusts the downloaded installer. You can also [verify it before
running it](docs/security.md#verify-a-release) or [install from local
files](docs/install.md#install-from-local-files). The bundle includes
Python and the local gateway. No `sudo` or system Python is needed.

Already on 2.6.1? Read [Coming from 2.6.1](docs/update.md#coming-from-261)
first. Your profiles and sessions are imported on first use. The old
gateway needs to give way to the new one.

## First run

Open a new terminal in your project and run `charmer`.

1. Press **Enter** to get charmer's own verified copy of Claude Code.
   It can copy a matching installation or download it from Anthropic.
2. Press **c** for **Providers and models**. Connect one provider. Press
   **Esc** to return to the card.
3. Check the lead, agents and providers. Press **Tab** to change profile,
   or **d** to pick a single model. **Enter** launches your choice.
4. If Claude Code asks about charmer's session folder, follow the
   [one-time trust step](docs/quickstart.md#trust-the-session-folder).

Press **?** on any screen for its keys. **h** opens Doctor. For a plain
text prompt after setup, use `charmer --line`.

### Back at the terminal

| To… | Run |
|---|---|
| See the built-in profiles and your copies | `charmer profile list` |
| See what a profile would launch | `charmer --profile balanced --print-launch` |
| Launch that profile | `charmer --profile balanced` |
| Pick a lead without a profile | `charmer direct` |
| Use just Astra, with all agents off | `charmer direct astra:high --no-subagents` |
| Choose a session to resume | `charmer -r` |
| Continue the last session in this folder | `charmer -c` |
| Find out what's blocking launch | `charmer doctor` |

### Inside Claude Code

- `/cm` shows the lineup. `/cm set implementer=sol:xhigh` changes one
  role. When prompted, run `/reload-plugins` before starting new agents.
- `/model` changes the lead now. **Press `s` for this session only.**
  Enter also saves the model for plain `claude`.
- `/exit` ends the session. You can resume it later.

## What you need

| Platform | Supported systems |
|---|---|
| Linux | x86-64 or ARM64, glibc 2.17 or newer |
| macOS | 13 or newer, Apple silicon or Intel |
| Windows | WSL 2 with a supported Linux distribution and a Linux home folder |

The full screen needs at least 80 columns and 24 rows. For signed
updates, use `ssh-keygen` from OpenSSH 8.1 or later.

charmer 3.0.0 uses Claude Code 2.1.352. It does not replace your `claude`
command or sign in to your existing Claude Code installation. The two
clients still share your Claude Code settings and project history.

## Before you connect

charmer is independent of Anthropic, OpenAI and the other providers.
Account sign-ins are for personal use only. Check the [account terms and
API key alternatives](docs/providers.md#accounts) before signing in.
Access, prices and usage limits depend on the provider and your plan.

A gateway on your computer sends each request to the chosen provider.
Using several providers can send project content to **each** of them.
charmer checks for new models and releases daily by default. See
[what leaves your computer](docs/security.md#network-requests) and
[how to turn off the daily check](docs/models-and-profiles.md#daily-check).

## Guides

| Task | Read |
|---|---|
| Install, set up your shell or uninstall | [Installation](docs/install.md) |
| Start a conversation and come back to it | [Quickstart](docs/quickstart.md) |
| Connect an account, key or your own server | [Providers](docs/providers.md) |
| Pick models, add new ones or edit a lineup | [Models and profiles](docs/models-and-profiles.md) |
| Resume, fork or change models mid-session | [Sessions](docs/sessions.md) |
| Check, restart or supervise the gateway | [Gateway](docs/gateway.md) |
| Update or return to the previous version | [Updates](docs/update.md) |
| Diagnose a problem | [Troubleshooting](docs/troubleshooting.md) |
| Check a signature or find out where keys live | [Security and privacy](docs/security.md) |
| Look up flags and JSON fields | [Command line](docs/cli.md) |

[Release notes](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) ·
[Report a security problem](SECURITY.md) · [MIT license](LICENSE)

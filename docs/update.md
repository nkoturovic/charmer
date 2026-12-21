# Install, update or go back

Use a terminal outside Claude Code. **Already on 2.6.1?** [Start here](#coming-from-261).

## Install

| System | Bundle target | Claude Code platform |
|---|---|---|
| Linux x86-64, glibc 2.17+ | `linux-x86_64` | `linux-x64` |
| Linux ARM64, glibc 2.17+ | `linux-aarch64` | `linux-arm64` |
| macOS 13+, Apple silicon | `darwin-arm64` | `darwin-arm64` |
| macOS 13+, Intel | `darwin-x86_64` | `darwin-x64` |

On Windows, install inside **WSL 2** with a Linux home folder, not `/mnt/c`.
On Apple silicon the installer chooses ARM64 even under Rosetta.

Use the [quick install](../README.md#install) or [verify the files first](security.md#verify-a-release).
You'll need `tar` with gzip, `sha256sum` or `shasum`, `curl` or `wget` for
downloads and OpenSSH 8.1+ for signatures. Allow space for two releases and
Claude Code copies. Doctor checks for at least 600 MB free.

The published `install.sh` accepts `--version X.Y.Z` and `--no-modify-path`.
If needed, it adds `~/.local/bin` to `.bashrc`, `.zshrc` or `.profile` unless
you opt out or the file is a link. For this terminal, use
`export PATH="$HOME/.local/bin:$PATH"`. For fish, run `fish_add_path ~/.local/bin`.
Check `charmer --version`, then [start in your project](../README.md#first-run).

### Install from local files

From **one [release](https://github.com/nkoturovic/charmer/releases)**, copy
`install.sh`, `MANIFEST.json`, `SHA256SUMS`, `SHA256SUMS.sshsig` and
`charmer-X.Y.Z-TARGET.tar.gz` into an empty directory. Keep their names.
For an offline install, also get the unmodified `claude` executable for the
platform above from Anthropic (2.1.353 for charmer 3.1.1). In that directory:

```sh
sh install.sh --from-dir .
~/.local/bin/charmer claude --from ./claude
```

Skip the second command if a matching copy is already installed. Installing
from disk doesn't disable [network requests](security.md#network-requests).

## Update

1. `charmer update --check` checks availability only. Run `charmer update`
   or press **u** on the card when offered. Review the size and versions.
   charmer verifies the release and gets any new Claude Code copy before switching.
   After **u** the card closes, as it is still the old version.
2. The running gateway still uses the old version. **Between turns**, run
   `charmer gateway restart`, then `charmer doctor`.
3. Exit and resume existing sessions to use the new client, models and settings.

`charmer update --from-dir DIR` reads the release files locally but can still
download Claude Code. For a disconnected machine, use the [local installer](#install-from-local-files).

### Go back one release

`charmer update --rollback` swaps the current and previous installations.
No key on screen does this. Check the version before confirming. Restart the
gateway and run Doctor as above. This doesn't restore settings. A later update
replaces the rollback choice. [Going back to 2.6.1](#go-back-to-261) takes
extra steps.

## Coming from 2.6.1

1. Finish your turns and exit all sessions. **Leave the old gateway running.**
   Under 2.6.1 run `charmer doctor`, `charmer providers list` and
   `charmer gateway status`. Check your sign-ins. If status shows a hold,
   [resolve it before updating](#if-261-holds-the-update).
2. Run `charmer update` and confirm. Check `charmer --version`. Run `charmer`
   and read the import notice **before launching**. Check skipped items,
   providers and profiles. Exit the card.
3. Run `charmer gateway restart` under charmer 3. It stops the old gateway and
   disables its user service if present. If any old sessions remain, cancel
   and exit them first or they can lose access to their models.
4. Run `charmer doctor`, reconnect if needed and resume with `charmer -r`.

### If 2.6.1 holds the update

A refreshed sign-in may not have been saved. Follow `charmer gateway status`;
a past failure in Doctor alone isn't an active hold. Don't kill the gateway,
stop its service or use the installer to bypass the check.

For a failed save, wait for the same credential to save successfully or
sign in again. Check `charmer providers list`. Only if the credentials are
in order and the hold remains, run `charmer gateway clear-hold` **under
2.6.1** between turns and type `clear-hold`. Recheck status before updating.

### What gets imported

On first use, charmer copies compatible settings, provider choices, models,
custom profiles and version 4 session records once. It keeps the saved port
(usually 8317). Named choices become model choices in each profile.
Unedited built-ins get new defaults; edited copies hide the originals.
`quality`, no longer built in, stays as your own profile.
To recover a built-in, copy your edits to another name, then remove your copy
under the original name.

Check your own servers in Providers (**c**). Mistral is now built in and
keeps your key: check that `charmer providers list` shows it connected.
Keyed servers need HTTPS. Older session formats, static headers, network
rules, approvals and test results don't carry over. `astra` now selects
GPT-6.3 and `muse-contributor` Muse Ember 1.1. Check scripts against the
[new JSON fields](cli.md#json-output).

### Go back to 2.6.1

charmer keeps one earlier version: after a later update, `--rollback`
returns to that 3.x release, not to 2.6.1.

1. Exit all sessions and unload any service you set up yourself. Run
   `charmer update --rollback` and confirm **2.6.1**. charmer stops a 3.x
   gateway, not a still-running 2.6.1 gateway. It restores the old service
   if it previously stopped or disabled it.
2. Under 2.6.1 run `charmer gateway restart`, then `charmer doctor --repair-all`.
   Check sign-ins. To return to charmer 3 while it is kept, roll back again
   and repeat the gateway switch.

Each version sees its own profiles and session records. 2.6.1 won't list
new 3.x sessions. Later 2.6.1 edits aren't imported again. Both versions
share the gateway token, API key file and sign-ins. These don't roll back.

## Uninstall

Exit all sessions, unload any service you set up and back up settings you
want to keep. `charmer uninstall` stops the gateway and removes charmer,
its Claude Code copies, settings, profiles, session records and marked
shell entries. Your own `claude`, its settings and conversations stay.

Deleting keys, gateway configuration, sign-ins and [signed-out backups](security.md#private-files)
takes **separate confirmation** (default No), even with `--yes`.
`--keep-credentials` skips that question. External key files always stay.
charmer reports what it kept. Uninstalling doesn't revoke provider access.

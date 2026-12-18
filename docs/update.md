# Update or go back

Use a regular terminal outside Claude Code. Wait for work in progress to
finish before restarting the gateway. **If you're on 2.6.1, read [Coming
from 2.6.1](#coming-from-261) before switching.**

## Update charmer 3

1. `charmer update --check` looks for a newer release without installing
   it. You may also see a release notice on the launch card after the
   [daily check](models-and-profiles.md#daily-check).
2. Run `charmer update` or press **u** on the card when an update is
   offered. Check the versions and download size. The plan also says if
   the new release needs a different Claude Code build. Choose **Update**
   to continue or **Cancel** to stay on the current version.
3. Once the update finishes, run `charmer --version`. The installed
   version changes immediately. A running gateway still uses the old
   program. Between turns, run `charmer gateway restart` and then
   `charmer doctor`.
4. Exit and resume older sessions to use the new Claude Code copy,
   model picker and agent settings. A gateway change can affect the
   models serving requests even before you resume.

The updater checks [the release signature](security.md#verify-a-release)
with `ssh-keygen` from OpenSSH 8.1 or later. It checks the archive against
the signed checksums, unpacks it beside the installed version and checks
that the included Python can run. When the required Claude Code version
changes, charmer obtains and verifies that copy **before** switching.

Without a terminal, `--yes` accepts the update plan. It doesn't skip
verification. If `ssh-keygen` is unavailable, install it or use the
[installer for the new release](install.md#install-the-latest-release).

### Update from local files

Use `charmer update --check --from-dir ./release` to check a downloaded
release, then `charmer update --from-dir ./release` to install it. Supply
the manifest, checksums, signature and bundle for this computer, with
their published names. See [install from local files](install.md#install-from-local-files).

`--from-dir` only applies to charmer's release files. If a different
Claude Code build is required and no matching local copy is available,
the updater still needs to download it from Anthropic. For a disconnected
computer, use the local installer and supply the new Claude Code file
separately.

## Go back one release

`charmer update --rollback` offers the previous installed version. The
card also offers **Go back** with **u** when a previous version exists.
Check the version before confirming. If you're going back to **2.6.1**,
follow [the extra steps below](#go-back-to-261).

Going back swaps the `current` and `previous` links. It doesn't fetch a
release or restore a backup of your settings. Between two 3.x releases,
restart the gateway after the swap and check Doctor. Rolling back again
swaps the versions back.

A fresh installation has no previous version. A later update replaces
the rollback choice. Don't count on a third version being kept.

## Coming from 2.6.1

Your 2.6.1 updater can install 3.0.0 directly. There are three separate
steps: installing the release, importing your setup and switching the
gateway. Allow time to check each before starting a new conversation.

### Before the update

1. Note any session IDs you need. Finish your turns and exit sessions
   started with 2.6.1. Keep its gateway running for now.
2. In a plain terminal, run `charmer doctor`, `charmer providers list`
   and `charmer gateway status` under **2.6.1**. Check that the sign-ins
   you use are present and that the gateway has no active hold.
3. If there's no hold, run `charmer update`. Read the plan and confirm.
   The 2.6.1 updater verifies the release and the new Claude Code build,
   keeps 2.6.1 for rollback and leaves the old gateway running.
4. Check `charmer --version`. Start `charmer` from your project to see
   the import result. Check your profiles **before** launching a session.

If you need to install from files, or have an earlier 2.x installation,
use the [3.0 installer](install.md) with the same home folder. It doesn't
run 2.6.1's hold check. Resolve any sign-in problem first; switching the
gateway can otherwise cost you a sign-in.

### If 2.6.1 holds the update

The hold means the old gateway may not have saved a refreshed sign-in,
or can't establish that it did. **Keep it running.** Follow the reason
shown by `charmer gateway status`. A warning about an earlier failure in
Doctor isn't by itself an active hold.

For a failed save, wait for a successful save of the same credential.
If none comes, sign in again as needed. Check `charmer providers list`.
If the credentials are in order and the hold remains, run
`charmer gateway clear-hold` under **2.6.1**, in a plain terminal between
turns, and type `clear-hold` to confirm. Check status again. Only retry
the update when the hold is gone. Don't bypass a held stop by killing
the process or stopping its service.

This is a 2.6.1 recovery step. Version 3 has no hold to clear.

### What gets imported

The first command that needs your setup creates
`~/.config/charmer/charmer.json` and imports the old settings once.
The notice lists counts and skipped items. Read it before pressing **i**
to dismiss it on the card.

| From 2.6.1 | What to expect in 3.0 |
|---|---|
| Your profiles and edited built-ins | Kept by name. Named choices become model and effort choices in each profile. |
| Unchanged built-in profiles | Use the new built-in choices. |
| Your providers and models | Imported when compatible. If the provider is now built in, as with Mistral, check the built-in address and the key name. |
| Disabled providers and account or key choices | Kept. Press Enter on a disabled provider to enable it. |
| Default profile, window, compaction, review rounds, kept variables | Check **Settings** on the card. |
| Gateway port, proxy and key file location | An explicit port stays. An existing gateway without a saved port normally keeps 8317. |
| Version 4 session records | New records under `~/.local/state/charmer/records/`. Existing 3.x records aren't overwritten. |
| Accounts and keys | The same files are used. Existing sign-ins can work immediately; the next sign-in asks you to agree to the new text. |

An edited built-in profile hides the new one. Copy your edited version
to another name first if you want to keep it, then remove the edited
version to reveal the built-in one.

Check skipped files. Older session formats, custom static headers, old
network declarations, route approvals and model test results don't
carry over. A server using an API key must use HTTPS. For a skipped HTTP
server, use HTTPS or a [keyless local endpoint](providers.md#your-own-server).

Review the [model table](models-and-profiles.md#model-table). In
particular, `astra` now means GPT-6.3 Astra, and OpenRouter names can
move to newer models. Check scripts against the [new JSON fields](cli.md#json-output).

### Switching gateways

Run `charmer gateway restart` under 3.0, or launch a session. When
charmer finds a running 2.x gateway, it stops it, disables its old user
service if present and starts the new gateway on demand. If old sessions
are still running, cancel the switch, exit those sessions and try again.
They can lose access to their models after the switch.

Check `charmer doctor`. Use `charmer -r` to resume your conversations
with the new client and settings. If a provider needs a new sign-in,
connect it in **Providers and models**.

## Go back to 2.6.1

1. Exit **all** charmer sessions. Run `charmer update --rollback` and
   confirm the previous version is 2.6.1. charmer stops the 3.x gateway,
   switches versions and re-enables the old service if it disabled it.
2. Under **2.6.1**, run `charmer gateway restart`, then
   `charmer doctor --repair-all`. Check sign-ins and reconnect if needed.
3. To return to 3.0, use `charmer update --rollback` under 2.6.1 while
   3.0 is still the retained version. Switch gateways again.

2.6.1 sees its own profiles and session records as they were before the
update. It doesn't list sessions started under 3.0. Older sessions resume
from the conversation IDs 2.6.1 last recorded. Your 3.x changes remain
for a later return; changes made under 2.6.1 aren't imported again.
The key file, account records and gateway token are shared, not rolled back.

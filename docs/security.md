# Security and privacy

charmer runs as you, **not in a sandbox**. A shell, hook or other program
running as your user can read your files. Trust a project and its tools
only if you're comfortable giving them that access.

## Verify a release

The [quick install](../README.md#install) trusts `install.sh`. It checks the
bundle, not itself. To verify the installer too:

1. Collect the [local install files](update.md#install-from-local-files).
   Add `src/charmer/data/release-trust/allowed_signers` from an independently
   trusted checkout. The `release@charmer` Ed25519 fingerprint is
   `SHA256:LN8n9Tr21eijMbM7Sk7AdQs1FBaQg//dfCc0zeZHD1E`.
2. Verify the checksum list with OpenSSH 8.1 or later:

   ```sh
   ssh-keygen -Y verify -f allowed_signers -I release@charmer \
     -n charmer-release -s SHA256SUMS.sshsig < SHA256SUMS
   ```

3. Only on success, run `sha256sum install.sh MANIFEST.json charmer-*.tar.gz`
   (on macOS use `shasum -a 256` instead of `sha256sum`). Compare each name
   and hash with `SHA256SUMS`. **Stop** if a check fails or an entry is
   missing. Otherwise review the script and run `sh install.sh --from-dir .`.

If signature support is unavailable, the installer can use its built-in
checksums for its own release only. A bad signature never triggers this
fallback. `charmer update` requires a valid signature to install.

Claude Code is separate. charmer checks its size and SHA-256 when copying
or downloading it. Launch checks size and executability; `charmer doctor`
rechecks the hash. Client updates are off for charmer's copy. Plain `claude`
and charmer still share Claude Code settings and project history.

## Private files

These paths are relative to your home, regardless of `XDG_*` settings.
Use directories owned by you (mode `0700`) and private files (`0600`),
not symlinks. Credentials are **plain text**. Protect backups too.

| Location | Contents |
|---|---|
| `~/.config/charmer/charmer.json` | Settings, profiles, providers and key names, not key values |
| `~/.config/charmer/secrets/provider-keys.env` or your selected key file | API keys |
| `~/.config/charmer/api-key` | Local gateway token |
| `~/.config/charmer/gateway.json` | Gateway token and keys. Protect any 2.x `config.yaml` and old keys too. |
| `~/.local/share/charmer/auth/` and `auth.signed-out.*` beside it | Sign-ins and backups, including refresh credentials |
| `~/.local/share/charmer/` | `claude/` holds client copies. `install/current` and `install/previous` point to installed releases. |
| `~/.local/state/charmer/` | `records/` and `scopes/` identify projects, sessions and models. |

Don't share raw logs. `~/.local/state/charmer/gateway/gateway.log` can contain
account names, addresses and provider errors. `charmer gateway logs` masks
known keys, not personal details.

The gateway listens on `127.0.0.1` over HTTP. Don't forward its port. A local
helper checks for charmer's gateway before supplying the token. Provider
keys are removed from the launch environment, as are other `*_API_KEY`
variables unless listed in **Keep variables**. Tools inherit what you keep.
Claude Code's Read tool is denied access to charmer's configuration, data
and key file. This doesn't restrict other programs running as you.

## Network requests

- **Sessions:** the local gateway sends prompts, conversation context, tool
  descriptions and results to the chosen providers. An aggregator can send
  them on to others. Check every role, not just the lead, before launching.
- **Accounts:** sign-in and token refresh contact the account provider. An
  interrupted refresh can require another sign-in.
- **Gateway startup:** even with local models, CLIProxyAPI can check the Grok
  version on `registry.npmjs.org` and fetch an Antigravity update manifest.
  Neither request includes provider credentials.
- **Downloads:** releases come from GitHub and its asset hosts. Claude Code
  comes from `downloads.claude.ai` if no matching local file is available.
- **[Daily or manual refresh](providers.md#new-models):** charmer checks the
  latest release, the signed catalog on GitHub and the model lists below
  for connected providers. No prompt is sent. Turning off daily checks
  doesn't stop the other connections, Claude Code's own requests or tools.
- **Adding a model or testing a provider** on screen requests its model list.

| Model list | Credentials sent |
|---|---|
| Anthropic and OpenAI, including key mode: public `router-for-me/models` on GitHub | None |
| OpenRouter `/api/v1/models` | None |
| DeepSeek `/models`, Kimi `/coding/v1/models`, Meta and Mistral `/v1/models` | The respective API key |
| Qwen Token Plan | No request |
| Your server: its list URL, or the base URL plus `/models` (Chat Completions) or `/v1/models` (Messages) | Its key if required |

Model-list requests don't follow redirects. The gateway can follow provider
redirects and hostname resolution can change. Use trusted endpoints only.
Keyless HTTP sends your work unencrypted, even on a private network.

## Catalog updates

A refresh can change provider addresses, models, efforts, profile defaults
and the client version reported to OpenAI. charmer accepts newer catalogs
for its major and minor version, signed with the release key in the
`charmer-catalog` namespace. It saves `catalog.json` and its signature in
`~/.local/state/charmer/`. Doctor rechecks the signature; ordinary launches
don't. If verification fails, set the suspect copy aside, run
`charmer models refresh` and check again before continuing. A catalog that
clashes with your own models isn't saved; the refresh says which name to change.

[Report a security problem privately](https://github.com/nkoturovic/charmer/security/advisories/new).

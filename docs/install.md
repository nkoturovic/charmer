# Install charmer

Use your own account, outside Claude Code. The installer writes to your
home folder. It does not need `sudo`, a system service or a Python
installation. If you have charmer 2.6.1, start with [the upgrade
instructions](update.md#coming-from-261).

## Check your system

| System | Bundle name ending | Requirements |
|---|---|---|
| Linux x86-64 | `linux-x86_64` | glibc 2.17 or newer |
| Linux ARM64 | `linux-aarch64` | glibc 2.17 or newer |
| Apple silicon | `darwin-arm64` | macOS 13 or newer |
| Intel Mac | `darwin-x86_64` | macOS 13 or newer |

- On Linux, use a distribution with glibc, not musl. The bundle includes
  CPython, terminal support and the gateway.
- On an Apple silicon Mac, the installer picks the ARM64 bundle even if
  your shell is running under Rosetta.
- On Windows, open your Linux distribution in **WSL 2** and install
  there. Keep your home folder on the Linux filesystem, not a mounted
  Windows drive such as `/mnt/c`. WSL 1 and native Windows aren't
  supported.

You need a shell, the usual Unix utilities including `tar` with gzip
support, and `sha256sum` or `shasum`. Use `curl` or `wget` for downloads.
Install `ssh-keygen` from OpenSSH 8.1 or later for signature checks.
Leave room for the unpacked bundle, a separate Claude Code executable
(about 320 MB on Linux x86-64) and an earlier version for rollback.

## Install the latest release

Start in an empty directory. The following downloads and runs a shell
script. To check the script first, see [Verify a release](security.md#verify-a-release).

```sh
curl -fsSLO https://github.com/nkoturovic/charmer/releases/latest/download/install.sh && sh install.sh
```

Use the published `install.sh`, not the template in a source checkout.
It checks the bundle for your system before unpacking it. A bad
signature or checksum stops installation. If signature verification is
unavailable, the installer can only use the checksums built into the
script for its own release.

Installer options:

- `--version X.Y.Z` chooses a release number, without the `v` in the tag.
- `--from-dir DIR` uses local release files instead of downloading them.
- `--no-modify-path` leaves your shell's startup files alone.

If `~/.local/bin` is missing from your search path, the installer prints
what to run in this terminal. For Bash, Zsh and other POSIX shells:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

It also adds a marked line to `.bashrc` for Bash, `.zshrc` for Zsh or
`.profile` for other shells, unless you opted out or the file is a link.
For fish, use `fish_add_path ~/.local/bin` yourself.

Check which version starts. For the 3.0.0 release:

```console
$ charmer --version
charmer 3.0.0
```

Next, open your project and follow the [quickstart](quickstart.md).

## Install from local files

1. On a connected computer, open the [release downloads](https://github.com/nkoturovic/charmer/releases).
   Put these five files from **one release** in an empty folder:
   `install.sh`, `MANIFEST.json`, `SHA256SUMS`, `SHA256SUMS.sshsig` and
   `charmer-X.Y.Z-TARGET.tar.gz`. Choose `TARGET` from the table above.
   Leave the archive compressed and keep all the file names unchanged.
2. Separately obtain the Claude Code executable for that release and the
   destination computer from Anthropic. For charmer 3.0.0 the version is
   **2.1.352**. The platform names in the manifest are `linux-x64`,
   `linux-arm64`, `darwin-arm64` and `darwin-x64`, respectively.
3. Transfer the files. In the release folder, with the Claude Code
   executable named `claude`, run:

   ```sh
   sh install.sh --from-dir .
   ~/.local/bin/charmer claude --from ./claude
   ```

The second step checks the size and SHA-256 before saving a separate
copy. It does not run the file you supplied. You can skip it if a
matching copy is already on this computer.

Local installation does not put charmer in an offline mode. See
[network requests](security.md#network-requests) before first use.

## Where files go

The locations below are relative to your home, including on macOS.
Changing `XDG_CONFIG_HOME` or `XDG_STATE_HOME` does not relocate them.

| Path | Contents |
|---|---|
| `~/.local/bin/charmer` | Launcher for the current version |
| `~/.local/share/charmer/install/versions/` | One folder per installed release |
| `~/.local/share/charmer/install/current` | Link to the active version |
| `~/.local/share/charmer/install/previous` | Link to the version you can go back to, if any |
| `~/.local/share/charmer/claude/` | Verified Claude Code copies by version |
| `~/.local/share/charmer/auth/` | Private account sign-ins |
| `~/.config/charmer/charmer.json` | Settings, profiles, providers and models |
| `~/.config/charmer/` | Also holds [private keys and gateway files](security.md#private-files) |
| `~/.local/state/charmer/` | Session records and generated files, model lists and gateway log |

The guides are also installed at
`~/.local/share/charmer/install/current/share/charmer/docs/`.

## Uninstall

Exit all charmer sessions. If you set up your own service, unload it
first. Back up any profiles or settings you want to keep. Then run
`charmer uninstall` in a separate terminal.

- The first question covers stopping the gateway and removing charmer,
  its client copies, settings, profiles and session records. It removes
  launcher files and shell lines marked by the installer.
- A separate question asks whether to remove credentials, including
  the gateway token and configuration, the key file in the configuration
  folder and current sign-ins. The default is **No**. `--yes` does not
  answer this question.
- `charmer uninstall --keep-credentials` skips the second question and
  keeps credentials. A key file outside charmer's configuration folder
  stays in place. Check for [signed-out backups](providers.md#sign-out)
  separately. Uninstalling does not revoke access with any provider.

Your own `claude` installation, Claude Code settings and conversations
are not removed.

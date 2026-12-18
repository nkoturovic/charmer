# Security policy

## Report a vulnerability privately

Use **Report a vulnerability** under the Security tab of the
[charmer repository](https://github.com/nkoturovic/charmer/security/advisories/new).
Please don't open a public issue or pull request for a security problem.

Include:

- the output of `charmer --version`, your operating system and CPU type;
- how you installed charmer and which feature is affected;
- the smallest steps that reproduce the problem with dummy data;
- what happened, what you expected and who could be affected.

If a Doctor finding helps explain the problem, share just the relevant
lines after checking for personal information. Paths, account names,
provider addresses and project names can identify you or someone else.

**Don't attach** an API key, token, sign-in file, gateway configuration,
raw log, transcript, environment dump or archive of a charmer folder.
If you think a credential has been exposed, revoke it at the provider.
Removing the local copy doesn't revoke it.

Expect an acknowledgement within a week. When a fix is ready, we'll
agree on a disclosure date with you. We'll credit you unless you prefer
otherwise.

## What this policy covers

Only the latest release receives security fixes. Reports about the
launcher, installer, updater, signed model catalog, gateway configuration
and charmer's changes to CLIProxyAPI belong here.

Report problems in upstream Claude Code or CLIProxyAPI to their projects
as well if they can be reproduced independently. Tell us how charmer is
affected, without sharing real credentials or private conversations.

The gateway is for one local user. It isn't designed to isolate programs
running under the same operating system account. See [security and
privacy](docs/security.md) for the files, network requests and limits of
those protections.

## Verify downloads

The Ed25519 public key is in
[`allowed_signers`](src/charmer/data/release-trust/allowed_signers).
The signing identity is `release@charmer`. Its fingerprint is:

```text
SHA256:LN8n9Tr21eijMbM7Sk7AdQs1FBaQg//dfCc0zeZHD1E
```

The `charmer-release` signature covers `SHA256SUMS`, which lists the
installer, release manifest and platform bundles. Catalog updates use a
separate `charmer-catalog` signature. The signing key stays out of CI.

A downloaded installer can't establish its own authenticity. Follow the
[verification steps](docs/security.md#verify-a-release) with a trusted
copy of the public key before running the script. If a signature fails,
stop and report where you obtained the files.

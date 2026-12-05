# Security policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's private vulnerability
reporting instead: open the repository's **Security** tab and choose **Report a vulnerability**.

Include what you found, how to reproduce it, and which version you used (Connect shows it in
**Settings**; the installer file name carries it too). We will confirm receipt, keep you updated, and
credit you in the release notes unless you prefer otherwise.

## Supported versions

Only the latest released version of Sharever Connect receives security fixes.

## Scope

In scope:

- the Windows app (`sharever_connect/`), its installer and its device authorization;
- the network engine `sharever-netd` and its relay ticket handling (`sharever_network/`).

The Sharever website and its APIs are a separate service. Report issues with them the same way; we
will route them.

## Design notes for reviewers

- A PC is linked to an account with a device code that the owner approves on the website. The
  device credential is stored with Windows DPAPI for the current user and is never written to logs.
- Connect only runs commands from a fixed list, each checked against a strict schema, and it reaches
  the game's RCON on the loopback address only.
- Sharever Network uses WireGuard. The relay forwards only traffic that carries a short-lived ticket
  signed by the website; the signing key is never part of this repository.
- Diagnostics are redacted before they leave the PC: paths, user names, addresses, Steam IDs and
  tokens are removed.

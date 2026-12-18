# Security policy

## Reporting a problem

Report security problems privately. Open the repository's **Security** tab, choose **Report a vulnerability**, and describe the problem in a GitHub security advisory. Do not open a public issue for a security problem.

Include the affected file or command, the commit, the steps to reproduce, and the impact you expect. The maintainers will acknowledge the report in the advisory thread and agree on a fix and disclosure date there.

## Scope

This is a research artifact. The most relevant problems are:

- credentials, notification topics, tokens, host names or other private values in tracked files or in the history;
- release tooling (`scripts/release/`) that could publish private data;
- campaign launch scripts that could run unexpected commands on an operator's machine.

Machine-local configuration (`campaign.local.yaml`, `release.local.yaml`) is never tracked; the `*.example` files show the expected shape.

## Supported versions

Only the latest release on the `release` branch receives fixes.

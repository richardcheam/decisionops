# Maintainer and historical references

- [Deployment and recovery](PORTFOLIO_DEPLOYMENT.md) covers Compose,
  Kubernetes, worker restart, rollback and database restore.
- [Commerce runbook](commerce/RUNBOOK.md) covers database setup and local checks.

## Local shop maintenance

- Open PostgreSQL with `bash scripts/demo.sh db`. Use `\dt` to list tables.
- Stop the shop with `bash scripts/demo.sh stop`. The volume keeps your data.
- Check readiness with `bash scripts/demo.sh health`.

## Reset the fictional Compose demo

This removes the demo’s PostgreSQL volume, including saved cases, messages and
replacements. Pick a demo mode from the
[quickstart](../README.md#run-the-demo) before restarting.
The current stack uses the `database_data` volume. Older volumes stay available
with their original order references. The current demo seeds clean references
such as `LYON` into a fresh volume.

```bash
COMMERCE_DEMO_RESET=decisionops bash scripts/demo.sh reset
bash scripts/demo.sh
```

## Project history

The [documentation before the cleanup](https://github.com/richardcheam/decisionops/tree/a816f6191af1b2ebda9863e1fa20ffdcf6416a14/docs)
contains the older walkthroughs, handoffs and experiment results. The
[design specifications](https://github.com/richardcheam/decisionops/tree/a816f6191af1b2ebda9863e1fa20ffdcf6416a14/docs/superpowers/specs)
are pinned to the same commit. Use the current [docs index](README.md) for
instructions that apply to the product today.

The [product tree before the repository cleanup](https://github.com/richardcheam/decisionops/tree/0cf3de4bc0e54a58f2f26d844059fd83b187c2ed)
preserves the older Docker stacks, standalone storefront, browser experiment,
training diagnostics, proposed AWS staging and generated reports. GitHub Pages
uses that commit’s offline report and exporter so the historical viewer can
still be reproduced.

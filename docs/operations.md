# DecisionOps AWS operations

For the recruiter-facing HTTPS demo, use the [public demo owner runbook](operations.md#public-demo-owner-runbook).
This guide covers the earlier private, rules-only preview and the common
backup and migration procedures. The operator owns AWS resource changes and
production promotion.

```mermaid
flowchart LR
  Operator[Operator through SSH tunnel] --> Web
  GHCR[GHCR release digests] --> Compose
  subgraph Lightsail["Paris Lightsail instance (4 GB)"]
    subgraph Compose["Private Docker Compose preview"]
      Web[Caddy and React] --> API[FastAPI]
      API --> DB[(PostgreSQL 16 persistent volume)]
      Workers[Execution and investigation workers] --> DB
    end
  end
  DB --> Backup[Private Lightsail backup bucket]
  Lightsail --> Snapshots[Daily Lightsail snapshots]
```

The proposed AWS pilot in the Shopify branch supplied the Paris region,
reviewed app and web build pattern, one HTTPS origin, persistent PostgreSQL,
and schema-aware rollback. This environment uses the roadmap's single
Lightsail host. The Shopify pilot's EC2, RDS, ECR and merchant credentials
belong to a separate workload. Review the prior design with
`git show origin/feat/shopify-returns-pilot:docs/PORTFOLIO_DEPLOYMENT.md`.

## Local release and restore rehearsal

Run these commands from the checkout with Docker Compose v2, OpenSSL, curl, jq and Bash.

```bash
docker build -f docker/Dockerfile.app -t decisionops-rehearsal-app:local .
docker build -f deploy/production/Dockerfile.web -t decisionops-rehearsal-web:local .
bash deploy/production/rehearse.sh
```

The rehearsal uses an isolated Compose project and synthetic credentials. It
creates a fresh PostgreSQL volume, migrates and seeds it, checks liveness and
readiness, validates a logical dump restore, and rejects two bad candidates. One
returns HTTP 503 at the web entry point. The other cannot start its execution
worker. Promotion checks both worker heartbeats, API readiness and the frontend
script. The rehearsal verifies that the original release and seed rows are back
in service. It removes its containers and volumes at exit. Use
`DECISIONOPS_PREVIEW_PORT=18181` if the default local rehearsal port is busy.
CI runs the same script. It also checks Terraform without credentials using
mock providers. PR lint, PostgreSQL tests, browser checks and the evaluation gate
run in the main verification workflow.

```bash
terraform -chdir=infra/terraform fmt -check -recursive
terraform -chdir=infra/terraform init -backend=false -input=false -lockfile=readonly
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform test
```

## First-time setup (human-run)

1. Sign in to the intended AWS account. Confirm the account ID with
   `aws sts get-caller-identity`, then confirm credit eligibility and expiry in
   Billing. Provide an email for the monthly account-wide USD alerts at $10, $25
   and $50. Alert thresholds use gross costs before credits and refunds and have
   a reporting delay. [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html)
2. Confirm bundle and blueprint availability. Use the Lightsail browser console
   for SSH, or import an operator public key into Lightsail in Paris and allow
   only the operator's and optional deployment runner's fixed IPv4 addresses.
   Check the output of the following read-only commands.

   ```bash
   aws lightsail get-bundles --region eu-west-3 --query "bundles[?bundleId=='medium_3_0']"
   aws lightsail get-blueprints --region eu-west-3 --query "blueprints[?blueprintId=='ubuntu_24_04']"
   aws lightsail get-bucket-bundles --region eu-west-3
   ```

3. In a private checkout with Terraform 1.12.x, set a globally unique bucket and the
   billing email in the copied variables file. Store Terraform state and its
   backups in an owner-controlled encrypted location. Use one operator for the
   local state and keep its last copy for teardown.

   ```bash
   umask 077
   cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
   ${EDITOR:-vi} infra/terraform/terraform.tfvars
   make infra-plan
   terraform -chdir=infra/terraform show decisionops.tfplan
   make infra-apply
   terraform -chdir=infra/terraform output
   aws lightsail get-instance-port-states --region eu-west-3 --instance-name decisionops
   ```

   Review resource counts, IAM and firewall before applying. Verify in the
   Lightsail console that the backup bucket is private, with object versioning
   disabled, and the static IP is attached. For an optional CI plan, configure
   a GitHub OIDC role restricted to this repository's `main` ref with read-only
   permissions, set `AWS_PLAN_ROLE_ARN` and `AWS_PLAN_BACKUP_BUCKET` as repository
   variables, and dispatch `aws-plan` on `main`. That job plans a fresh stack.
   Use the operator's saved state for actual change and destroy plans.

4. On the host, install Docker Engine and its Compose v2 plugin, plus Git, Bash,
   jq, curl, flock and AWS CLI v2. Create `/opt/decisionops` as a private
   checkout of the reviewed revision. Give Docker access only to the deploy
   account and operators. Record the SSH host key through the browser console
   and use that key for client verification. For private GHCR packages, sign
   in on the host with an account and token limited to reading those packages.
   Protect the Docker credential store and SSH keys. Keep them out of the repo
   and build context. [Install Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
5. For later model activation, review the model catalogue for Converse support,
   lifecycle and regional availability. AWS currently lists older Mistral Large
   in Paris and the in-region Ministral 3B/8B models in Ireland and other regions.
   The 8B catalogue entry also lists geographic runtime access in Paris while its
   model card supplies no geographic inference ID. Confirm any Paris profile
   with the account's Bedrock control plane before granting access. Obtain
   approval for any change of inference geography. The preview has no model
   client credentials, egress, live evaluation or calls by default.

   ```bash
   aws bedrock list-foundation-models --region eu-west-3 --by-provider 'Mistral AI'
   aws bedrock list-inference-profiles --region eu-west-3 --type-equals SYSTEM_DEFINED
   ```

   Use the operator account to review Bedrock model access and any applicable AWS
   Marketplace terms. Once the app integration and budgets are tested, add only
   verified model and profile ARNs to `bedrock_model_arns`. [Regional availability](https://docs.aws.amazon.com/bedrock/latest/userguide/models-region-compatibility.html)
   [Ministral 3 8B model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-mistral-ai-ministral-3-8b.html)
   [First-time model access](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html)

## Publish and deploy the private preview (human-run)

Set the repository variable `DECISIONOPS_PUBLISH_IMAGES=true` before the
reviewed push to `main` that should publish the images. If the code is already
on `main`, an owner-approved empty commit on a clean up-to-date checkout can
trigger packaging of the same tree. Use that new commit's digests. The publish
job pushes SHA-tagged artifacts to GHCR
after infrastructure checks, the release rehearsal and the same-SHA application
suite, including the model-free evaluation gate. Copy the app and web
`sha256:…` digests from its summary. The host pulls by digest. An update to
`main` cannot trigger SSH deployment.

For deployment from GitHub Actions, create environment `production` with
required reviewers, prevent self-review, and restrict it to `main`. Use a
dedicated Linux runner labelled `decisionops-production` in a runner group
restricted to this workflow and with a fixed egress IPv4 allowed by Terraform.
Keep it off the Lightsail host and out of PR jobs. Add the environment secrets below.

| Secret | Value |
|---|---|
| `PREVIEW_SSH_HOST` | `operator@host-or-static-ip`, using the actual deployment login |
| `PREVIEW_SSH_KEY` | Private key for that deployment login |
| `PREVIEW_SSH_KNOWN_HOSTS` | Host key in OpenSSH known-hosts format, verified out of band |
| `PREVIEW_RUNTIME_ENV` | Exactly two lines, `POSTGRES_PASSWORD=<hex>` and `COMMERCE_STAFF_PASSWORD=<hex>`. Generate each independently with `openssl rand -hex 32`. Preserve the database password across image promotions. |

Dispatch **Verify and package production preparation** on `main` with action
`deploy-private-preview` and the two digests from the selected main SHA. On the host, stage the reviewed
checkout before dispatching production promotion.

```bash
cd /opt/decisionops
git fetch origin main
git checkout --detach "$RELEASE_SHA"
test "$(git rev-parse HEAD)" = "$RELEASE_SHA"
```

Set `RELEASE_SHA` to the published 40-character commit first. The workflow
re-runs the app checks, matches both digests to the SHA tags and checks the host
checkout before it changes services. A reviewer approves the explicitly
dispatched job. The SSH command passes the passwords on stdin, and the host
writes the successful release's environment with mode 600. If required
reviewers or a fixed-IP runner are unavailable, run the same release command
manually on the host.

```bash
cd /opt/decisionops
# Set APP_IMAGE and WEB_IMAGE to the reviewed GHCR name@sha256:digest references.
# Store the same two-line environment in a private file outside the checkout.
bash deploy/production/release.sh "$APP_IMAGE" "$WEB_IMAGE" < "$SECRET_FILE"
curl --fail http://127.0.0.1:8180/health
curl --fail http://127.0.0.1:8180/ready
```

Open an SSH tunnel from a private workstation with the permitted address.
Use the Terraform output for the host and the configured SSH username.

```bash
ssh -N -L 8180:127.0.0.1:8180 "$SSH_HOST"
```

The preview opens at `http://127.0.0.1:8180`. Use the `operator` login and
the deployment's staff password. Keep the synthetic shared store private.

## Rollback and schema changes

A release runs migrations on first boot and checks the installed Alembic
revision before subsequent promotions. Readiness failures restore the active
image references with the active environment. If first boot fails readiness,
it stops the preview processes and preserves the volume. Use
`bash deploy/production/release.sh --rollback` on the host to try the previous
successful release. It proceeds only when the installed schema matches.

For a new schema, verify a backup and restore, stage the migration in a
disposable copy, and test the previous release against the new schema if
rollback depends on compatibility. Pause traffic and workers before upgrading
a stateful database. Until there is a tested schema migration and recovery
procedure for that revision, use a separate restored volume to stage the
upgrade. Keep the previous stack and volume intact through the switch. Treat
any manual database restore as a separate recovery decision and reconcile
completed business actions before starting workers again.

Inspect the currently configured services on the host.

```bash
docker compose --project-directory "$PWD" -f deploy/production/compose.prod.yaml --env-file .env.production ps
docker compose --project-directory "$PWD" -f deploy/production/compose.prod.yaml --env-file .env.production logs --tail=100
```

## Backup, restore and rotation (human-run)

The instance's automatic snapshots are a host-level recovery path. For a
logical copy, use an AWS CLI profile for the dedicated Terraform-created
runtime user. Create its access key in IAM and configure it interactively on
the host (`aws configure --profile decisionops-backup`). The key is created
outside Terraform to avoid storing it in state. Do not copy it into the app
containers. Start with one private manual backup.

```bash
cd /opt/decisionops
AWS_PROFILE=decisionops-backup DECISIONOPS_BACKUP_BUCKET="$BACKUP_BUCKET" \
  bash deploy/production/backup.sh
```

After successful upload, schedule it in the deploy user's cron. Replace
`BACKUP_BUCKET_NAME` with the Terraform output, and configure cron to report
failures to the operator. This example runs every day.

```cron
15 2 * * * PATH=/usr/local/bin:/usr/bin:/bin AWS_PROFILE=decisionops-backup DECISIONOPS_BACKUP_BUCKET=BACKUP_BUCKET_NAME /opt/decisionops/deploy/production/backup.sh
```

The script maps each UTC weekday to one object key and overwrites just that
slot. With versioning off this keeps seven daily copies under normal
operation. A failed upload preserves the prior copy, so monitor successful
runs and object ages. The runtime user can write only those seven keys.
Restore and deletion use separate, owner-controlled credentials.

Download a known-good slot into a private directory on the host using an
owner-controlled restore profile. Stage the restore in a new database and
inspect it before considering any production change.

```bash
umask 077
restore_dir=$(mktemp -d)
recovered="$restore_dir/recovered.dump"
checkout=/opt/decisionops
aws --profile decisionops-restore s3api get-object --region eu-west-3 \
  --bucket "$BACKUP_BUCKET" --key "$BACKUP_KEY" "$recovered"
dc=(docker compose --project-directory "$checkout"
    -f "$checkout/deploy/production/compose.prod.yaml"
    --env-file "$checkout/.env.production")
"${dc[@]}" exec -T database pg_restore --list < "$recovered"
"${dc[@]}" exec -T database createdb -U decisionops restored_preview
"${dc[@]}" exec -T database pg_restore -U decisionops -d restored_preview \
  --exit-on-error < "$recovered"
"${dc[@]}" exec -T database psql -U decisionops -d restored_preview \
  -Atqc 'SELECT version_num FROM alembic_version; SELECT count(*) FROM orders;'
```

Choose `BACKUP_KEY` from the bucket listing, for example `postgres/day-1.dump`.
Compare the restored revision and order counts with the selected backup and
validate the restored app separately before a cutover. The local rehearsal
covers PostgreSQL dump/restore. The Lightsail upload, slot retention and
download round trip require an operator verification after approval.

To rotate the AWS key, create a second key, update the host profile, upload
a backup and confirm it with the restore profile, then deactivate and delete
the old key. Rotate the staff password by updating the environment secret
and promoting the same digests. To rotate the PostgreSQL password, pause
access and workers, back up, use PostgreSQL's interactive `\password decisionops`
command, update both host release files and the GitHub secret under restricted
permissions, and recreate the containers before checking readiness. Rotate
SSH, GHCR and any future Langfuse credentials through their owning services.

## Public launch and monitoring

Use the [public demo owner runbook](operations.md#public-demo-owner-runbook) for the Stockholm host,
public HTTPS, public model caps and visitor isolation. Configure an existing
uptime monitor to check the public `/health` URL and review `/status` for
model mode and budget. Keep the public stack in its separate Terraform state.

## Monthly cost estimate

Plan for roughly **$26 per month before taxes, usage overages and credits** for
the private rules-only base case. This estimate uses the 2026-12-04 listed Paris
Lightsail Linux 4 GB public IPv4 bundle, the smallest Lightsail object storage
bundle, and 20 GB-month of aggregate incremental snapshot storage. Snapshot
usage is an assumption and should be checked after one retention cycle. The
storage bundle assumes the seven logical dumps together fit within its quota.
The attached static IP and notification-only budget add no recurring charge.
[Lightsail pricing](https://aws.amazon.com/lightsail/pricing/)
[Snapshot and static IP billing](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-frequently-asked-questions-faq-billing-and-account-management.html)
[AWS Budgets pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/)

To refresh the estimate, add the current instance and backup bundle rates to
billable snapshot GB-month times the snapshot rate, then add any usage
overages. For a later model-enabled launch, calculate input and output token
cost separately for each model using the selected region's rates. A proposed
$5 monthly model allocation would bring this scenario to about **$31 per
month**, or roughly three months on $100 in eligible credits. It is an
allocation for planning. The app must enforce a separate hard cap before
launch. DNS registration, tracing beyond the free allocation, and GHCR or
runner charges are excluded. [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)
[Langfuse pricing](https://langfuse.com/pricing)

## Teardown (human-run)

Disable the uptime monitor, remove DNS, disable automatic image publishing,
and remove the runner and production environment secrets when retiring the
preview. Stop the backup cron and app. Save any approved backup and its
recovery instructions. As the account operator, empty the seven backup slots
after confirming retention, remove any old object versions, and delete the
runtime IAM access keys. Terraform protects a non-empty bucket by default.

```bash
docker compose --project-directory "$PWD" -f deploy/production/compose.prod.yaml --env-file .env.production down
terraform -chdir=infra/terraform plan -destroy
make infra-destroy
```

Destroy Terraform resources from the checkout with the original state. Check
Lightsail for retained snapshots and unattached IPs, IAM for runtime access
keys, and Billing for leftover charges. Keep only explicitly retained backups.

## Private preview checks still open

The operator owns real account planning, Terraform apply and the hosted
private deployment. Local mock plans cover configuration and policy shape.
See the [public demo runbook](operations.md#public-demo-owner-runbook) for public URL acceptance.

## Public demo owner runbook

The public release runs the fictional Maison Paris shop at one HTTPS origin. A
visitor selects **Try demo** and gets a private copy of the shop for three hours.
Use the customer and staff views to report order `FR-10501`, investigate it,
approve the exact replacement and confirm creation. Both views share the visitor
session. Use a fresh browser profile for a second visitor. Enter fictional text
only.

### Prepare a release

The owner runs the AWS commands after checking the plan. The public stack uses
its own Terraform state and SSH key in Stockholm.

Pick the release by commit, not by tag: a commit on `main` whose CI is green. Tags are only labels, and the
publish and release steps below are pinned to the full SHA.

```bash
git fetch origin main --tags
RELEASE_SHA=<the full 40-character SHA of the chosen commit on main>
git checkout --detach "$RELEASE_SHA"
cd infra/terraform/public
cp terraform.tfvars.example terraform.tfvars
aws ssm get-parameter --region eu-north-1 \
  --name /aws/service/canonical/ubuntu/server/noble/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query Parameter.Value --output text
# Set ami_id, your Stockholm EC2 SSH key name and your IPv4 /32 in terraform.tfvars.
terraform init -lockfile=readonly
terraform plan -out=decisionops.tfplan
terraform show decisionops.tfplan
terraform apply decisionops.tfplan
terraform output -raw public_url
```

The **Verify and package production preparation** workflow has a manual
`publish` action. Run it from `main` when `main` points to the chosen release
SHA. Copy the full app and web digest references from the job summary. On the
first publication, make both packages public in GitHub Packages if needed,
then rerun `publish` to verify anonymous pulls.

### Set up the host and release

SSH to `ubuntu@<static-ip>` with the imported key. On the Ubuntu 24.04 host,
install Docker with Compose, Git, curl and jq. Log back in after adding your
user to the Docker group.

```bash
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 git curl jq
sudo usermod -aG docker "$USER"
```

Add a 2 GiB swap file. The containers have memory limits and no swap of their own, so a
runaway service is stopped and restarted instead of slowing the others; swap is a cushion for the
host itself (a spike in the Docker daemon, a package upgrade, page cache pressure). Ubuntu cloud
images have none.

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-decisionops.conf
sudo sysctl --system > /dev/null
swapon --show && free -h      # expect a 2G /swapfile and 2.0Gi of swap
```

Keep the secret file outside the checkout. Use the same database password on
subsequent releases. The EC2 instance profile supplies Bedrock access. Cloud
traces are optional. If you enable them, put the EU base URL and the two
Langfuse keys in the local secret file. The default sample rate is 10% and
public traces redact free text.

```bash
sudo install -d -o "$USER" /opt/decisionops
git clone https://github.com/richardcheam/decisionops /opt/decisionops
cd /opt/decisionops
RELEASE_SHA=<the same full SHA you published>
git checkout --detach "$RELEASE_SHA"
test "$(git rev-parse HEAD)" = "$RELEASE_SHA"
umask 077
test -e "$HOME/decisionops-runtime.env" ||
  printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)" > "$HOME/decisionops-runtime.env"

HOSTNAME_PUBLIC="<static-ip>.sslip.io"
APP_IMAGE="<app-reference-from-GHCR-job-summary>"
WEB_IMAGE="<web-reference-from-GHCR-job-summary>"
bash deploy/production/release.sh --require-sha "$RELEASE_SHA" \
  --public "$HOSTNAME_PUBLIC" "$APP_IMAGE" "$WEB_IMAGE" < "$HOME/decisionops-runtime.env"
```

Replace the placeholder values before running the release. Caddy stores its
ACME state on disk and redirects HTTP to HTTPS. PostgreSQL stays on the
internal Compose network. The script runs migrations on first release,
checks readiness and restores the previous images if a same-revision release
fails. For a schema change, use the [backup and migration procedure](operations.md#rollback-and-schema-changes)
and schedule the database change separately. To roll back a same-revision
release, run `bash deploy/production/release.sh --rollback`.

The app reserves the maximum priced request before calling Bedrock and then
settles against reported token usage. The defaults are $0.50 per UTC day and
$5 per UTC month across all visitors. An ambiguous timeout retains its
reservation. The limits govern only model usage estimated from the configured
rates. With Devstral as the Copilot model (about $0.0012 a turn, $0.0024 for the dearest measured turn, one turn capped at $0.01), the $0.50 daily cap
allows about 426 turns a day and the $5 monthly cap about 4,250 a month, which is the cap that binds (about 137 turns a day on average); photo reading
and investigations draw on the same caps. The numbers are generated in `docs/evaluation.md` ("Fit with the public spend caps"). Nova Micro, the current
Copilot default, costs about a sixteenth of that. Confirm current account rates before enabling public models. For a
rules-only release, add `COMMERCE_PUBLIC_BEDROCK=0` to the secret file.

### The owner showcase store (MCP and signed intake)

Visitors get sandboxes and nothing else: no keys, no intake API, no approval links. To let an
assistant (Claude Code or Claude Desktop) or a helpdesk reach the agents on the public host, the owner can run **one
showcase store** of the fictional shop next to the sandboxes. It is a separate private-mode copy in
its own database schema (`showcase`), served by its own services (`showcase-api`, `agent-mcp`,
`webhook-worker`, `showcase-investigator`, `showcase-worker`; compose profile `showcase`). It is
off unless you enable it, and a visitor sandbox never shares its keys, its data or its secrets.

What the proxy exposes for it, and nothing more: `https://<host>/mcp` (the keyed agent MCP server),
`/api/v1/*` (HMAC-signed intake) and `/api/approval-links/*` (the approval page). **Keys are issued
only on the server, by the owner**; no public endpoint creates, lists or revokes one. All limits
still apply: a key is read-only unless you give it the investigate scope, it has a daily cap on
investigations and a per-minute rate limit, it can never approve, confirm, execute, escalate or
send, and with `COMMERCE_SHOWCASE_MODE=bedrock` the showcase ledger caps model spend at $1 a day and
$31 a month. The default mode, `rules`, costs nothing. Webhook auto-investigation stays off until
you switch it on.

Enable it with four more lines in the secret file (all hexadecimal, 32 characters or more), then
release as usual. The first release creates the schema, migrates it and seeds the fictional shop.

```bash
cat >> "$HOME/decisionops-runtime.env" <<EOF
COMMERCE_SHOWCASE=1
COMMERCE_SHOWCASE_MODE=rules
COMMERCE_SHOWCASE_PASSWORD=$(openssl rand -hex 24)
COMMERCE_APPROVAL_LINK_SECRET=$(openssl rand -hex 24)
COMMERCE_INTEGRATION_SECRET=$(openssl rand -hex 24)
EOF
```

`COMMERCE_SHOWCASE_PASSWORD` is the login of the user `owner`, who opens approval links and confirms
creation. Keep the file private. Changing the two link and integration secrets invalidates every
outstanding link and signing key.

**Issue a key on the server** (the secret is shown once; only its hash is stored):

```bash
compose=(docker compose --env-file .env.production -f deploy/production/compose.prod.yaml)
showcase() { "${compose[@]}" exec -T showcase-api python -B -m decisionops.store.showcase "$@"; }
showcase issue-agent-key --label "Claude Code" --investigate --daily 10   # omit --investigate for read-only
showcase issue-intake-key --label "helpdesk"                                  # id and signing secret
showcase settings --webhook-url https://hooks.example.com/decisionops         # outbound webhooks (https only)
showcase settings --auto-investigate on --auto-daily-cap 5                    # off by default
showcase keys                                                                 # list
showcase revoke KEY-xxxxxxxx                                                  # or an ik_ intake key
```

**Claude Code** (from a separate folder, default local scope, never `--scope project`, which would
write the key into a committed `.mcp.json`):

```bash
claude mcp add --transport http decisionops-showcase "https://$HOSTNAME_PUBLIC/mcp" \
  --header "Authorization: Bearer dok_..."
claude mcp list
claude mcp remove decisionops-showcase    # when done; also: showcase revoke KEY-...
```

**Claude Desktop** uses the same HTTPS endpoint through `mcp-remote`, with no `--allow-http`; see the config in
[the MCP client guide](integration.md#connecting-to-the-public-deployment-instead-https). The
approval link it hands back opens `https://<host>/api/approval-links/...`: sign in as `owner` with
the showcase password and press **Approve this proposal**. That approves and creates nothing. Only then
does the page show a second, separate button, **Confirm and create** (its own request, with a new
one-time token, the same Origin and JSON checks and the same `owner` login). Press it to create the
replacement. The whole story completes in the browser; creation is still a separate human action.
The same step is available as `POST /api/approval-links/confirm` (the body is the `confirm_token` the
approval returned) or from the case in the Copilot.

Production would put the approval page behind your single sign-on (OIDC); the one-time token, the
Origin check and the rule that opening a link approves nothing stay the same.

**Helpdesk intake** signs each request as in [integration.md](integration.md#signing), against
`https://<host>/api/v1/intake/messages`.

`deploy/production/rehearse.sh --public` rehearses all of this locally: it enables the showcase,
issues keys, calls `/mcp` over the rehearsal's HTTPS, investigates FR-10501, opens the approval page
(without approving), sends one signed intake message, and checks that a visitor session finds no
key or integration route.

### Enable dense policy lookup

Full-text lookup is available on first launch. To enable Titan V2 and the
pinned MiniLM selector, transfer the [two pinned files](development.md#repeat-the-development-only-policy-reranker-comparison)
to the host in a directory named `minilm`. The reranker runs as its own small internal service
(`reranker`, no published port, no database, no model credentials) that loads the model on the first
request and unloads it after five idle minutes; the API calls it and falls back to full text if it is
down. The service refuses to start on files that differ from the measured release, and the API checks
the service's reported hashes again before it trusts a score.

```bash
compose=(docker compose --env-file .env.production -f deploy/production/compose.prod.yaml)
docker volume inspect decisionops-production_policy_models
docker run --rm --network none \
  -v "$PWD/minilm:/source:ro" -v decisionops-production_policy_models:/models \
  --user 0:0 --entrypoint sh "$APP_IMAGE" -c 'cp -R /source/. /models/'
"${compose[@]}" restart reranker      # it started with an empty volume and reports "no_model"
"${compose[@]}" exec -T reranker python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8780/health').read().decode())"
"${compose[@]}" exec -T api python -m decisionops.store.public_policy
```

The health line should say `"status":"ready"` and list the two pinned hashes (`"loaded":false` until
the first policy question, and again after an idle period). The first question after an idle period
loads the model, which takes about a second on top of the Titan call, so it can miss the 300 ms
retrieval budget; later ones score in tens of milliseconds.

The index command embeds the fixed fictional policy and shares the public
spend caps. If the Bedrock request fails, full-text lookup remains available.

### Verify the public URL

```bash
curl -fsS "https://$HOSTNAME_PUBLIC/ready"
curl -fsS "https://$HOSTNAME_PUBLIC/status.json"
curl -s -o /dev/null -w '%{http_code}\n' "https://$HOSTNAME_PUBLIC/api/session"
```

Expect ready, a reported mode and budget on the status page, and HTTP 401
without a visitor cookie. In a clean browser run `FR-10501` from customer
report to verified replacement. Confirm that a second visitor cannot open
the first case. Check `/status` after the investigation to see whether
Bedrock responded. A model fallback leaves the investigation and approval flow
available. Local rehearsal uses synthetic data and a local CA. It does not
verify public ACME issuance or the account's Bedrock access.

### Release with a database migration

Most releases change no schema. Some do: migration `0039` (the **Confirm and create** step on the approval
page) widens one check constraint, and a later release can add more. `release.sh` applies migrations on the
**first** deployment only. On later releases it checks that the installed revision of the main schema equals the
head of the new image, and **refuses** (restoring the previous release) when it does not, so a release with a new
migration needs the steps below. The owner showcase has its own schema; `release.sh` upgrades that one itself
(`showcase-setup` runs `alembic upgrade head` there), and new visitor sandboxes are built at the current head.

Everything here is run on the host as the deploy user, from `/opt/decisionops`, after the
[release checkout](#set-up-the-host-and-release). Nothing here creates or changes AWS resources except the
optional snapshot, which is an owner-run command with your admin profile.

```bash
cd /opt/decisionops
compose=(docker compose --env-file .env.production -f deploy/production/compose.prod.yaml)
RELEASE_SHA=<the full SHA you published>      # the release checked out and published
APP_IMAGE="<app-reference-from-GHCR-job-summary>"
WEB_IMAGE="<web-reference-from-GHCR-job-summary>"
HOSTNAME_PUBLIC="<static-ip>.sslip.io"
```

**1. Does this release have a migration?** Compare the installed revisions with the new image's head. Equal means
no migration: skip to the normal release command and ignore the rest of this section.

```bash
psql_db() { "${compose[@]}" exec -T database psql -U decisionops -d decisionops -Atqc "$1"; }
INSTALLED=$(psql_db 'SELECT version_num FROM alembic_version')
INSTALLED_SHOWCASE=$(psql_db 'SELECT version_num FROM showcase.alembic_version' || true)
NEW_HEAD=$(DECISIONOPS_APP_IMAGE="$APP_IMAGE" "${compose[@]}" run --rm --no-deps migrate alembic heads | awk 'NF { print $1 }')
echo "installed=$INSTALLED showcase=$INSTALLED_SHOWCASE new_head=$NEW_HEAD"
```

**2. Back up first, and prove the backup reads.** Keep a copy off the host and another on it. The upload uses the
backup profile from [operations.md](operations.md#backup-restore-and-rotation-human-run).

```bash
AWS_PROFILE=decisionops-backup DECISIONOPS_BACKUP_BUCKET="$BACKUP_BUCKET" bash deploy/production/backup.sh
umask 077
BACKUP="$HOME/pre-release-$(date -u +%Y%m%dT%H%M%SZ)-$INSTALLED.dump"
"${compose[@]}" exec -T database pg_dump -U decisionops -Fc decisionops > "$BACKUP"
"${compose[@]}" exec -T database pg_restore --list < "$BACKUP" > /dev/null && ls -l "$BACKUP"
```

Optional, from your workstation with the admin profile (a whole-disk recovery point; `INSTANCE` as in
[Run the instance only when needed](#run-the-instance-only-when-needed)):

```bash
VOLUME=$(aws ec2 describe-instances --instance-ids "$INSTANCE" --region eu-north-1 \
  --query 'Reservations[0].Instances[0].BlockDeviceMappings[0].Ebs.VolumeId' --output text)
aws ec2 create-snapshot --volume-id "$VOLUME" --region eu-north-1 --description "before $RELEASE_SHA"
```

**3. Pause the app, then migrate the main schema with the new image.** Readiness checks the *exact* schema
revision, so the old release reports not-ready as soon as the schema moves (and the new one is not ready until it
has). Plan a short outage (a few minutes) and run steps 3 and 4 back to back, so visitors see the site as
unavailable only briefly. No data is lost: the app is stopped, the database keeps running.

```bash
"${compose[@]}" stop frontend api reranker staff-investigator showcase-api agent-mcp webhook-worker showcase-investigator showcase-worker
DECISIONOPS_APP_IMAGE="$APP_IMAGE" "${compose[@]}" run --rm --no-deps migrate
psql_db 'SELECT version_num FROM alembic_version'      # must now equal $NEW_HEAD
```

**4. Release as usual.** The script now sees matching revisions, upgrades the showcase schema, starts the new
images and checks readiness. If readiness fails it tries to restore the previous images, which cannot become
ready on the new schema: go to *Roll back* below.

```bash
bash deploy/production/release.sh --require-sha "$RELEASE_SHA" \
  --public "$HOSTNAME_PUBLIC" "$APP_IMAGE" "$WEB_IMAGE" < "$HOME/decisionops-runtime.env"
```

**5. Verify.**

```bash
psql_db 'SELECT version_num FROM alembic_version'                 # equals $NEW_HEAD
psql_db 'SELECT version_num FROM showcase.alembic_version'        # equals $NEW_HEAD
"${compose[@]}" ps                                                # every service Up / healthy
curl -fsS "https://$HOSTNAME_PUBLIC/ready"
```

Then walk the story that the migration affects. For `0039`: with a showcase key, investigate FR-10502, open the
approval link as `owner`, press **Approve this proposal** (nothing is created), then **Confirm and create**.
Run the [public URL checks](#verify-the-public-url) and glance at `docker stats --no-stream` against the
[memory limits](#memory-and-instance-size).

**6. Roll back.** Either the release failed readiness or it went live and you want the previous one back. The
previous images only run on the previous schema, and `release.sh --rollback` refuses while the schema differs, so:
stop the app, downgrade **using the new image** (the old one does not know the new revision), then roll back the
images.

```bash
"${compose[@]}" stop frontend api reranker staff-investigator showcase-api agent-mcp webhook-worker showcase-investigator showcase-worker
DECISIONOPS_APP_IMAGE="$APP_IMAGE" "${compose[@]}" run --rm --no-deps migrate alembic downgrade "$INSTALLED"
DECISIONOPS_APP_IMAGE="$APP_IMAGE" "${compose[@]}" run --rm --no-deps showcase-setup alembic downgrade "$INSTALLED_SHOWCASE"
bash deploy/production/release.sh --rollback
psql_db 'SELECT version_num FROM alembic_version'                 # equals $INSTALLED again
```

- The `0039` downgrade deletes unused confirmation links (they only exist between an approval and its
  confirmation) and restores the earlier constraint. A downgrade that drops data says so in that
  migration's `downgrade()`: read it before running.
- *Data is wrong or missing.* Do not downgrade. Treat it as a recovery decision: stage the backup in a new
  database as in [operations.md](operations.md#backup-restore-and-rotation-human-run), inspect it, and reconcile
  completed business actions (replacements, claims) before starting workers on restored data.

### Memory and instance size

The numbers below are the second measurement (M17-I), taken after the policy reranker moved out of the API
into a shared internal service. The first one (M17-H, `results/scale/m17h-memory/`) had the model inside the
API: idle 745 MiB, burst 1795 MiB.

Measured with `deploy/production/memory-load.sh`, a hook of the public rehearsal
(`DECISIONOPS_PUBLIC_REHEARSAL_HOOK=$PWD/deploy/production/memory-load.sh bash deploy/production/rehearse.sh --public`,
after building both images as `.github/workflows/production.yml` does).
It builds the production Compose stack from the release images with everything the live site runs:
the database, the API, the policy reranker service, the sandbox investigator, the owner's showcase
(API, investigator, execution worker), the agent MCP server, the webhook worker and the web proxy. It
samples `docker stats` about once a second and then drives, in phases: idle; seven visitor sandboxes
(the demo admits eight and the rehearsal holds one) each running the Copilot story over HTTPS
(attention, investigate FR-10501, approve, confirm, the lost-parcel batch, a policy question, drafts);
keyed MCP calls and signed helpdesk intake on the showcase; three worst-case photos (25 megapixels,
under the 5 MB upload limit) through the real sanitiser; the reranker scoring five-passage requests through
the service's real client; a burst of all of them at once; and a final wait of five minutes to see the model unload.
Raw samples and the summary are in `results/scale/m17i-memory/`; `scripts/memory_report.py` produced the table.

| Container | Peak working set | Kernel peak, with page cache | Idle | Limit |
|---|---:|---:|---:|---:|
| agent-mcp | 105 MiB (end) | 107 MiB | 102 MiB | 256 MiB |
| api | 230 MiB (burst) | 233 MiB | 114 MiB | 384 MiB |
| database | 203 MiB (burst) | 266 MiB | 82 MiB | 512 MiB |
| frontend | 23 MiB (unloaded) | 24 MiB | 18 MiB | 128 MiB |
| reranker | 508 MiB (unloaded) | 565 MiB | 62 MiB | 640 MiB |
| showcase-api | 429 MiB (burst) | 448 MiB | 103 MiB | 768 MiB |
| showcase-investigator | 90 MiB (unloaded) | 98 MiB | 88 MiB | 256 MiB |
| showcase-worker | 82 MiB (unloaded) | 90 MiB | 82 MiB | 192 MiB |
| staff-investigator | 128 MiB (reranker) | 137 MiB | 91 MiB | 256 MiB |
| webhook-worker | 42 MiB (end) | 44 MiB | 42 MiB | 128 MiB |

- **Sum of the ten peaks: 1840 MiB. Highest total at one instant:
  1818 MiB (1.78 GiB), in the burst.** By phase, the highest total was: idle 773, visitors 956, mcp-intake 978, photos 1286, reranker 1489, burst 1818, cooldown 1415, unloaded 1436, end 1006 (MiB).
- All 7 visitor stories and the 7 burst stories finished (a replacement created each time),
  all MCP and intake runs succeeded, and no container was killed for memory.
- **The reranker service** is 62 MiB empty, 496 MiB with the model loaded and scoring, and 78 MiB
  again after the idle period (the service frees the model and returns the pages with `malloc_trim`). The
  model costs about 434 MiB. Tuning ONNX Runtime (no CPU memory arena or memory pattern, one thread,
  at most 256 tokens a pair) saved roughly 60 to 140 MiB against the old settings and changed no score on this
  machine (largest difference 0.0 over 720 held-out pairs); the optimizer-level options do change scores, so they are not used.
- **A worst-case photo costs about 290 MiB while it is decoded** (57 MiB before, 345 MiB at the peak
  in the showcase API). Two at once fit in its 768 MiB limit. The 25-megapixel cap in
  `decisionops/domain/evidence_images.py` is what sets this; halving it roughly halves the spike.
- The rehearsal has no AWS credentials, so specialists used their rules fallback, and the webhook worker
  was measured idle and retrying (the SSRF guard refuses a local receiver).

**Against the targets for fitting `t3.small`.** Idle containers under about 1.0 GiB: **met**, 773 MiB
(0.75 GiB). Burst peak under about 1.4 GiB: **not met**, 1818 MiB
(1.78 GiB). Moving the model into its own service does not lower the peak when a
policy question lands during the busiest moment, because the model is needed then; it lowers the steady state
and makes the model loadable only when asked. With the reranker off (leave `COMMERCE_POLICY_RERANKER_DIR`
unset and do not fill the volume, so lookup is full text) the same burst would be about 1384 MiB
(1.35 GiB), but the host still needs about 0.8 GiB (an estimate, not a measurement on EC2:
Ubuntu, Docker, containerd and one shim per container), which is 2.2 GiB in total against about 1.9 GiB visible on `t3.small`.
Containers cannot swap (`memswap_limit` equals `mem_limit`), so the 2 GiB swap file only absorbs host pages.

**Recommendation: keep `c7i-flex.large` (4 GiB) as the default.** The burst plus the host is about
2.6 GiB, 64% of 4 GiB, with the page cache and the swap file spare. To try
`t3.small` anyway, set `instance_type = "t3.small"` and leave the reranker off; expect swapping under a burst
and re-measure on the real instance. Options that would close more of the gap, none done here: halve the photo pixel cap (about
150 to 200 MiB less in a burst), merge small processes (below), or serve the reranker from a hosted endpoint.

**Merging the showcase processes: not done.** The showcase investigator (88 MiB), execution worker
(82 MiB), agent MCP server and webhook worker are 0.3 GiB between them. Folding them into one process would save only the
duplicated interpreter and imports (an estimated 100 to 150 MiB), and it is not safe: `public_demo()` reads a
process-wide environment variable and visitor sandboxes must hold no keys (M17-F, with tests that check it), the
CLI guard needs the `showcase` `search_path`, and one crashing worker would take the MCP endpoint down with it.
The main `worker` does not run in public mode, so there is nothing to merge it into.

Memory limits are set per container in `deploy/production/compose.prod.yaml` from these peaks (each at
least 1.25 times its peak; `tests/test_memory_limits.py` checks this against the saved measurement).
`memswap_limit` equals `mem_limit`, so a container that exceeds its limit is stopped and restarted
(`restart: unless-stopped`) rather than swapping and slowing the others. The limits add up to more than the
host's free memory on purpose: they are caps, not reservations. After a change that makes a service
heavier, re-run the measurement and revise the limits.

**Cost.** `t3.small` is listed at about $0.0216 an hour in Stockholm (about $16 a month), per a
[third-party price list](https://www.doit.com/compute/spot/eu-north-1/t3.small). I could not confirm
the Stockholm price of `c7i-flex.large` from AWS. `c7i.large` is listed at $0.0955 an hour
([same source](https://www.doit.com/compute/spot/eu-north-1/c7i.large)), and AWS prices the flex
family below it, so expect roughly $0.09 an hour, **about $65 a month**, which is **about $50 a month
more** than `t3.small`. Check the [EC2 on-demand price list](https://aws.amazon.com/ec2/pricing/on-demand/)
for eu-north-1 before you apply. The AWS Free Plan covers an eligible type until its credits or
six months run out. Add the 30 GB gp3 volume, the public IPv4 address, transfer and model use as
before. If you stop the instance between demos (next section), compute is not billed while it is off.

### Run the instance only when needed

The public stack can be stopped between demos. Everything below is run by the owner with an admin AWS
profile; nothing here creates or changes infrastructure, and the Terraform plan does not change.

```bash
export AWS_PROFILE=<admin-profile> AWS_REGION=eu-north-1
INSTANCE=$(terraform -chdir=infra/terraform/public output -raw instance_id)

aws ec2 stop-instances  --instance-ids "$INSTANCE"
aws ec2 wait instance-stopped --instance-ids "$INSTANCE"

aws ec2 start-instances --instance-ids "$INSTANCE"
aws ec2 wait instance-running --instance-ids "$INSTANCE"
curl -fsS "$(terraform -chdir=infra/terraform/public output -raw public_url)/ready"   # allow a minute or two
```

- **The URL stays the same.** The address is an Elastic IP associated with the instance, so it survives a
  stop and start, and so does the `sslip.io` name made from it. Do not release the address. Caddy's
  certificates live in the `caddy_data` volume on the disk, so HTTPS comes back without a new request.
- **The stack comes back by itself** when Docker starts at boot (`systemctl is-enabled docker` should say
  `enabled`; the services use `restart: unless-stopped`). Visitor sandboxes are temporary and may have
  expired while it was off. If `/ready` does not answer after a few minutes, run `"${compose[@]}" ps` on the host.
- **A stopped instance still costs the disk and the address, not compute.** Instance hours stop; the 30 GB gp3 volume and
  the public IPv4 address keep billing.

| Item | Running, per hour | Stopped, per month | Source and confidence |
|---|---:|---:|---|
| `c7i-flex.large` instance | about $0.09 | $0 | Derived from a third-party `c7i.large` price ($0.0955/h) less the flex discount; **not confirmed** from AWS for eu-north-1: check the [EC2 on-demand price list](https://aws.amazon.com/ec2/pricing/on-demand/) |
| Public IPv4 address (Elastic IP) | $0.005 | about $3.65 | [VPC pricing](https://aws.amazon.com/vpc/pricing/): billed whether or not it is attached |
| 30 GB gp3 volume | about $0.0033 | about $2.40 | $0.08 per GB-month baseline from the [EBS volume types page](https://aws.amazon.com/ebs/volume-types/); Stockholm not confirmed, check [EBS pricing](https://aws.amazon.com/ebs/pricing/) |
| **Total** | **about $0.10** | **about $6** | Add transfer, model use (capped at $5 a month by default) and tax |

  A day of demos (say 8 hours) is under $1; leaving it running for a 730-hour month is about $70.
- **Free Plan.** Stopped hours do not use the plan's instance hours, but the disk and the address still draw on
  the credits; the plan's period does not pause.

### Estimate and teardown

The default Stockholm host is `c7i-flex.large` with 4 GiB of RAM (see Memory and instance size
above for why). Use `instance_type = "t3.small"` only for a lighter stack (no showcase, no
reranker). For more memory, set `"m7i-flex.large"` for 8 GiB, or `"t3.medium"` to keep the previous
size on an existing deployment. Resizing an existing instance means stopping and starting it, so
review the plan and schedule the downtime. [EC2 Free Tier](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html)
[EC2 resizing](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-resize.html)

The default EC2 type is listed as eligible for the AWS Free Plan, which lasts up to six
months or until the account uses its credits. Check the AMI's eligibility and
your remaining credits before applying. If your account is limited to a single
region, leave the optional Paris backup bucket unset. Use
`COMMERCE_PUBLIC_BEDROCK=0` if your account cannot use the EU inference profiles.
For a paid-account estimate, add Stockholm On-Demand instance hours, 30 GB-month
of gp3, and one public IPv4 address. Allow separately for outbound transfer,
optional backups, model usage and tax. The app defaults to a $5 monthly cap
on configured model usage. [AWS Free Tier terms](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier.html)
[Account regions](https://docs.aws.amazon.com/accounts/latest/reference/project-regions.html)
[EC2 pricing](https://aws.amazon.com/ec2/pricing/on-demand/) [Storage](https://aws.amazon.com/ebs/pricing/)
[IPv4](https://aws.amazon.com/vpc/pricing/) [Bedrock](https://aws.amazon.com/bedrock/pricing/)

To tear down, take a final backup if needed, empty the optional backup bucket
if you intend to delete it, then review and run `terraform destroy` from
`infra/terraform/public` using the original state. Confirm that the EC2
instance, EBS volume and Elastic IP are gone. Stopping EC2 alone leaves storage
and the allocated address billable.

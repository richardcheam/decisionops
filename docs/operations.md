# DecisionOps AWS operations

The prepared stack is a **private, rules-only preview of the fictional store**. Only
the loopback web port is published. A public reviewer release still needs visitor
isolation, model cost limits, measured monitoring, and a public ingress rehearsal.
Bots and CI use the local rehearsal. The operator owns AWS resource changes and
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

## Public launch, monitoring and scale (human-run after application work)

Use a dedicated DNS A record pointing at the static IPv4. For a short-lived
preview without a registered domain, resolve `<static-ip>.sslip.io` and check
that it resolves to the same IP. The current Caddyfile uses loopback HTTP
through the SSH tunnel. The public release needs a proper Caddy site configured
for that hostname, persistent ACME data, public 80/443 bindings, and an HTTPS
test with the designated origin. Keep the database and application services
unpublished. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)

Before exposure, verify the visitor sandbox and concurrency cap, rate limits,
daily and monthly model budget, rules fallback and incident drill. Install an
external uptime monitor against `/health`, configure Langfuse Cloud credentials
and redaction, and verify that `/status` displays only measured uptime, latency,
mode, model spend and the latest evaluation. Run the synthetic visitor load
test and a browser journey against the final URL. Record the measured limits,
end-to-end test result and backup drill in the milestone record.

For an approved scale-up, take and verify a new logical backup and snapshot,
build a larger Lightsail instance from that snapshot, validate the restored
services privately, and move the static IP only after the new instance passes.
Reconcile the replacement with Terraform state before subsequent plans. Both
instances and unattached IPs can incur costs during the switch.
[Lightsail scale-up procedure](https://docs.aws.amazon.com/lightsail/latest/userguide/how-to-create-instance-from-snapshot.html)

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

## Acceptance still open

- Account approval, credentials, the actual Terraform plan and apply, and the
  hosted deploy all require the operator. Local mock plans cover configuration
  and policy shape.
- Bedrock model selection in Paris, Converse/cascade integration, model-aware
  readiness, spend controls and per-visitor isolation still gate a public rollout.
- Nightly live evaluations, public status and external uptime checks, measured
  load and outage drills, and the browser acceptance against the public URL are
  pending. The local rollback and logical restore exercise covers the private
  preview.

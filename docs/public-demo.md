# Public demo owner runbook

The public release runs the fictional Maison Paris shop at one HTTPS origin. A
visitor selects **Try demo** and gets a private copy of the shop for three hours.
Use the customer and staff views to report order `FR-10501`, investigate it,
approve the exact replacement and confirm creation. Both views share the visitor
session. Use a fresh browser profile for a second visitor. Enter fictional text
only.

## Prepare a release

The owner runs the AWS commands after checking the plan. The public stack uses
its own Terraform state and SSH key in Stockholm.

```bash
git fetch origin main --tags
git checkout v1.0-rc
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

## Set up the host and release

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
git checkout --detach v1.0-rc
umask 077
test -e "$HOME/decisionops-runtime.env" ||
  printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)" > "$HOME/decisionops-runtime.env"

RELEASE_SHA=$(git rev-parse HEAD)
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
rates. Confirm current account rates before enabling public models. For a
rules-only release, add `COMMERCE_PUBLIC_BEDROCK=0` to the secret file.

## The owner showcase store (MCP and signed intake)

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
[mcp-clients.md](mcp-clients.md#connecting-to-the-public-deployment-instead-https). The
approval link it hands back opens `https://<host>/api/approval-links/...`: sign in as `owner` with
the showcase password and press **Approve this proposal**. That approves and creates nothing. Confirm
the creation as `owner`:

```bash
curl -fsS -u "owner:$SHOWCASE_PASSWORD" -H 'Content-Type: application/json' \
  -H "Origin: https://$HOSTNAME_PUBLIC" -d '{"operation_id":"OP-..."}' \
  "https://$HOSTNAME_PUBLIC/api/cases/<case id>/execute"
```

Production would put the approval page behind your single sign-on (OIDC); the one-time token, the
Origin check and the rule that opening a link approves nothing stay the same.

**Helpdesk intake** signs each request as in [integration.md](integration.md#signing), against
`https://<host>/api/v1/intake/messages`.

`deploy/production/rehearse.sh --public` rehearses all of this locally: it enables the showcase,
issues keys, calls `/mcp` over the rehearsal's HTTPS, investigates FR-10501, opens the approval page
(without approving), sends one signed intake message, and checks that a visitor session finds no
key or integration route.

## Enable dense policy lookup

Full-text lookup is available on first launch. To enable Titan V2 and the
pinned MiniLM selector, transfer the [two pinned files](development.md#repeat-the-development-only-policy-reranker-comparison)
to the host in a directory named `minilm`. The app checks both hashes.

```bash
compose=(docker compose --env-file .env.production -f deploy/production/compose.prod.yaml)
docker volume inspect decisionops-production_policy_models
docker run --rm --network none \
  -v "$PWD/minilm:/source:ro" -v decisionops-production_policy_models:/models \
  --user 0:0 --entrypoint sh "$APP_IMAGE" -c 'cp -R /source/. /models/'
"${compose[@]}" exec -T api python -m decisionops.store.public_policy
```

The index command embeds the fixed fictional policy and shares the public
spend caps. If the Bedrock request fails, full-text lookup remains available.

## Verify the public URL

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

## Memory and instance size

Measured with `deploy/production/memory-load.sh`, a hook of the public rehearsal
(`DECISIONOPS_PUBLIC_REHEARSAL_HOOK=$PWD/deploy/production/memory-load.sh bash deploy/production/rehearse.sh --public`).
It builds the production Compose stack from the release images with everything the live site runs:
the database, the API with the policy reranker loaded, the sandbox investigator, the owner's showcase
(API, investigator, execution worker), the agent MCP server, the webhook worker and the web proxy. It
samples `docker stats` about once a second and then drives, in phases: idle; seven visitor sandboxes
(the demo admits eight and the rehearsal holds one) each running the Copilot story over HTTPS
(attention, investigate FR-10501, approve, confirm, the lost-parcel batch, a policy question, drafts);
keyed MCP calls and signed helpdesk intake on the showcase; three worst-case photos (25 megapixels,
under the 5 MB upload limit) through the real sanitiser; the reranker scoring passages; and a burst
of all of them at once (a second Copilot story per visitor, MCP, intake, photos and the reranker).
Raw samples and the summary are in `results/m17h-memory/`; `scripts/memory_report.py` produced the
table.

| Container | Peak working set | Kernel peak, with page cache | Idle | Limit now |
|---|---:|---:|---:|---:|
| agent-mcp | 104 MiB (cooldown) | 105 MiB | 102 MiB | 256 MiB |
| api | 724 MiB (reranker) | 768 MiB | 126 MiB | 1024 MiB |
| database | 200 MiB (burst) | 242 MiB | 100 MiB | 512 MiB |
| frontend | 21 MiB (burst) | 23 MiB | 17 MiB | 128 MiB |
| showcase-api | 437 MiB (burst) | 454 MiB | 94 MiB | 768 MiB |
| showcase-investigator | 97 MiB (photos) | 102 MiB | 91 MiB | 256 MiB |
| showcase-worker | 89 MiB (burst) | 90 MiB | 81 MiB | 192 MiB |
| staff-investigator | 140 MiB (burst) | 142 MiB | 91 MiB | 256 MiB |
| webhook-worker | 44 MiB (cooldown) | 45 MiB | 44 MiB | 128 MiB |

- **Sum of the nine peaks: 1856 MiB. Highest total at one instant:
  1795 MiB (1.75 GiB), in the burst.** By phase, the highest total was: idle 745, visitors 919, mcp-intake 934, photos 1262, reranker 1471, burst 1795, cooldown 953 (MiB).
- All 7 visitor stories and the 7 burst stories finished (a replacement created each time),
  all MCP and intake runs succeeded, and no container was killed for memory.
- **The reranker is the largest single item.** In the API process the ONNX model costs about
  450 to 460 MiB once it has scored passages (67 MiB before, 524 MiB after in the last run; 453 MiB in
  an earlier one). The API container peaked at 724 MiB with it, against about 190 MiB without it.
  It touched its old 768 MiB limit 233 times, so its limit is now 1 GiB. To save about 0.5 GiB, leave
  `COMMERCE_POLICY_RERANKER_DIR` unset: full-text lookup remains.
- **A worst-case photo costs about 290 MiB while it is decoded** (57 MiB before, 345 MiB at the peak
  in the showcase API). Two at once fit in its 768 MiB limit. The 25-megapixel cap in
  `decisionops/domain/evidence_images.py` is what sets this; halving it roughly halves the spike.
- The Bedrock client is loaded in these processes in every run; a model call adds a short HTTPS
  request, not memory. The rehearsal has no AWS credentials, so specialists used their rules fallback.
  The webhook worker was measured idle and retrying: the SSRF guard refuses a local receiver, so no
  delivery could succeed in the rehearsal.

**The host.** Docker Desktop's VM showed 1023 MiB in use outside these containers (median;
1228 MiB at most), but that VM runs Docker Desktop's own services and is not the Ubuntu
host. For the EC2 host, **estimate about 0.8 GiB** for Ubuntu 24.04 (systemd, SSH, the SSM agent),
the Docker daemon (264 MiB resident here, with 9 containers running) and containerd (53 MiB), one
`containerd-shim` per container (about 15 MiB each), and kernel structures. That figure is an
estimate, not a measurement on EC2.

Two caveats. The run was on Apple Silicon (arm64); the live host is x86-64, where Python and
ONNX Runtime memory is usually similar and can be somewhat higher, so keep a margin. And the visitor
count is the demo's own cap of eight: that is the worst case the site admits.

**Recommendation: use `c7i-flex.large` (4 GiB), which is now the Terraform default.**
`t3.small` (2 GiB, about 1.9 GiB visible) would be over the line on every reading: the stack idles
at 745 MiB, so idle plus the host is about 1.5 GiB, and the burst peak plus the host is about
2.6 GiB. Even without the reranker the peak is about
2.1 GiB. On 4 GiB the same peak plus the host is about
64% of memory, which leaves the page cache and the swap file spare.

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
before.

## Estimate and teardown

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

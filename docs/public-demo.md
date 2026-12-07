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

## Estimate and teardown

The default Stockholm host is `t3.small` with 2 GiB of RAM and standard CPU
credits. In the local production Compose browser journey and admission burst,
the four running service containers had a combined sampled peak of about
527 MiB. The measurement used the M12c images with Bedrock calls capped at zero
and excludes host overhead and the optional reranker. For more memory, set
`instance_type = "c7i-flex.large"` for 4 GiB or `"m7i-flex.large"` for 8 GiB.
Set `"t3.medium"` explicitly to preserve the previous instance size on an existing
deployment. Review the plan before changing the size and schedule downtime
for the EC2 stop and restart. [EC2 Free Tier](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html)
[EC2 resizing](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-resize.html)

The default EC2 type is eligible for the AWS Free Plan, which lasts up to six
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

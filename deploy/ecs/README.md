# Deploying to ECS (Fargate)

Terraform for running `slack_bot.py` (all three slash commands) as an ECS
Fargate service behind an internet-facing ALB, so Slack can reach it over
HTTPS.

## What this creates

- ECR repo to hold the container image
- ECS cluster + Fargate service + task definition
- ALB (HTTPS, redirects 80→443) + target group, health-checked on `/healthz`
- Two IAM roles: an **execution role** (what ECS needs to start the task --
  pull the image, write logs, fetch secret values) and a **task role**
  (what the app itself can do at runtime -- by default, nothing except
  optionally assuming your read-only AWS role)
- Secrets Manager entries for `ANTHROPIC_API_KEY`, `SLACK_BOT_TOKEN`,
  `SLACK_SIGNING_SECRET` (created empty -- you populate the real values,
  see below)
- An S3 bucket (`use_s3_docs = true`, the default) that `sync_docs.py` pulls
  into `/data` at container start -- this is the easiest way to get doc
  content (the security standards PDF, Terraform modules, runbooks, skills)
  into the container without it needing to authenticate to anything at
  runtime: you upload to S3, redeploy, done.
- Optionally, an EFS volume also mounted at `/data` (`use_efs_docs = true`,
  also the default) -- the two compose: S3 is what you update, EFS just
  means the synced files persist across task restarts instead of being
  re-pulled every time. Either one alone is also fine (see Notes below).

This module expects an **existing VPC** (with private subnets that have NAT
egress, and public subnets for the ALB) -- it doesn't create one.

## Steps

1. **Build and push the image** (do this once before the first `apply`,
   since the task definition references a specific tag):

   ```bash
   cd ../..   # repo root, where the Dockerfile is
   aws ecr get-login-password --region us-east-1 | \
     docker login --username AWS --password-stdin <account-id>.dkr.ecr.us-east-1.amazonaws.com
   docker build -t agent-swarm .
   docker tag agent-swarm:latest <account-id>.dkr.ecr.us-east-1.amazonaws.com/agent-swarm:latest
   docker push <account-id>.dkr.ecr.us-east-1.amazonaws.com/agent-swarm:latest
   ```

   (You can also run `terraform apply -target=aws_ecr_repository.app` first
   if the repo doesn't exist yet to get its URL, then build/push, then
   `apply` the rest.)

2. **Configure and apply**:

   ```bash
   cp terraform.tfvars.example terraform.tfvars
   # edit terraform.tfvars: vpc_id, subnet IDs, acm_certificate_arn, etc.
   terraform init
   terraform apply
   ```

3. **Populate the real secret values** (never put these in `.tfvars` --
   they're created as placeholders on purpose):

   ```bash
   aws secretsmanager put-secret-value --secret-id agent-swarm/ANTHROPIC_API_KEY --secret-string sk-ant-...
   aws secretsmanager put-secret-value --secret-id agent-swarm/SLACK_BOT_TOKEN --secret-string xoxb-...
   aws secretsmanager put-secret-value --secret-id agent-swarm/SLACK_SIGNING_SECRET --secret-string ...
   ```

   Then force a new deployment so the running tasks pick up the real
   values: `aws ecs update-service --cluster agent-swarm --service agent-swarm --force-new-deployment`.

4. **Populate the docs** (standards PDF, Terraform modules, runbooks, skills).
   Default/recommended path -- S3:

   ```bash
   BUCKET=$(terraform output -raw docs_s3_bucket)
   aws s3 cp security-standards.pdf s3://$BUCKET/standards/security-standards.pdf
   aws s3 sync ./modules/  s3://$BUCKET/modules/
   aws s3 sync ./runbooks/ s3://$BUCKET/runbooks/
   aws s3 sync ./skills/   s3://$BUCKET/skills/
   aws ecs update-service --cluster agent-swarm --service agent-swarm --force-new-deployment
   ```

   The redeploy re-runs `sync_docs.py`, which pulls everything under the
   bucket into `/data`. **To update docs later** (e.g. monthly, when the
   standards doc changes): re-upload to S3, then run that same
   `update-service --force-new-deployment` command -- no image rebuild
   needed. Point `app_env`'s `SECURITY_STANDARDS_PDF_URL` /
   `SWARM_MODULES_DIR` / etc. (in `terraform.tfvars`) at the matching
   `/data/...` paths, matching the S3 key prefixes you used.

   Alternatives, if you'd rather not use S3:
   - **EFS directly**: mount the file system from
     `terraform output efs_file_system_id` somewhere you can write to it
     (a jump host, a Cloud9 box) and skip `sync_docs.py` (`use_s3_docs = false`).
   - **Bake into the image**: `COPY` the docs into the image in the
     `Dockerfile` instead, and set `use_s3_docs = false`, `use_efs_docs = false`.
     Simplest, but needs a rebuild + push whenever a doc changes.

5. **If wiring in the read-only AWS role** (`aws_readonly_tools.py`): set
   `aws_readonly_role_arn` in `terraform.tfvars`, then add this module's
   `task_role_arn` output as an allowed principal in that role's trust
   policy -- the two sides have to agree, Terraform only sets up this
   module's half.

6. **Point Slack at it**: `terraform output alb_dns_name`, then set your
   Slack app's slash command URLs to
   `https://<that>/slack/swarm-check`, `/slack/ask-swarm`, `/slack/ask-team`.

## Notes

- `desired_count` defaults to 1 -- bump it, and consider adding
  `aws_appautoscaling_target`/`policy` resources, once you have real usage
  patterns to scale against. Not included here since there's nothing to
  size it against yet.
- The task role is deliberately minimal (assume-role only). If you add
  more AWS-touching tools later, prefer widening the *assumed read-only
  role's* permissions over the task role itself -- keeps the blast radius
  of a compromised task the same.
- `image_tag_mutability = "IMMUTABLE"` on the ECR repo means you can't push
  over an existing tag -- use a new tag (e.g. the git SHA) per deploy and
  update `image_tag` in `terraform.tfvars`.

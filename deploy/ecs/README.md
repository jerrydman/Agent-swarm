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
- Optionally, an EFS volume mounted at `/data` in the container, for the
  doc directories (`SWARM_STANDARDS_DIR` etc.) to live in independently of
  the image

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

4. **If using EFS for docs** (`use_efs_docs = true`, the default): mount
   the file system from `terraform output efs_file_system_id` somewhere you
   can write to it (a one-off EC2 instance, a Cloud9 box, or a small sync
   job), and populate `standards/`, `modules/`, `runbooks/`, `skills/`
   subdirectories to match wherever `app_env` points `SWARM_STANDARDS_DIR`
   etc. If you'd rather not run EFS, set `use_efs_docs = false` and `COPY`
   the docs into the image in the `Dockerfile` instead (simpler, but needs
   a rebuild when docs change).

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

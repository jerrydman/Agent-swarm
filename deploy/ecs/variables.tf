variable "aws_region" {
  description = "Region to deploy into"
  type        = string
  default     = "us-east-1"
}

variable "name" {
  description = "Base name for all resources (cluster, service, repo, etc.)"
  type        = string
  default     = "agent-swarm"
}

# --- Networking: this module expects an existing VPC, not one it creates ---

variable "vpc_id" {
  description = "Existing VPC to deploy into"
  type        = string
}

variable "private_subnet_ids" {
  description = "Private subnet IDs for the ECS tasks (should have NAT egress for the Anthropic/Slack/Confluence APIs)"
  type        = list(string)
}

variable "public_subnet_ids" {
  description = "Public subnet IDs for the internet-facing ALB (Slack needs to reach this)"
  type        = list(string)
}

variable "acm_certificate_arn" {
  description = "ACM certificate ARN for the ALB's HTTPS listener (Slack requires HTTPS)"
  type        = string
}

# --- Container image ---

variable "image_tag" {
  description = "Tag to deploy from the ECR repo this module creates (e.g. a git SHA or 'latest')"
  type        = string
  default     = "latest"
}

# --- Task sizing ---

variable "task_cpu" {
  description = "Fargate task CPU units (256 = .25 vCPU, 512 = .5 vCPU, etc.)"
  type        = string
  default     = "512"
}

variable "task_memory" {
  description = "Fargate task memory, MiB"
  type        = string
  default     = "1024"
}

variable "desired_count" {
  description = "Number of running tasks"
  type        = number
  default     = 1
}

variable "log_retention_days" {
  description = "CloudWatch log retention for the ECS task logs"
  type        = number
  default     = 30
}

# --- App configuration: non-secret env vars passed straight to the container ---

variable "app_env" {
  description = <<-EOT
    Non-secret environment variables for the app, e.g.
    { SWARM_STANDARDS_DIR = "/data/standards", AWS_REGION = "us-east-1",
      CONFLUENCE_BASE_URL = "https://yourco.atlassian.net/wiki" }
  EOT
  type        = map(string)
  default     = {}
}

# --- Secrets: created as empty Secrets Manager entries; populate values out-of-band
# (console, CLI, or your secrets-rotation pipeline) rather than in state ---

variable "secret_names" {
  description = "Logical names of secrets the app needs, surfaced as env vars of the same name (e.g. ANTHROPIC_API_KEY, SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, CONFLUENCE_API_TOKEN)"
  type        = list(string)
  default = [
    "ANTHROPIC_API_KEY",
    "SLACK_BOT_TOKEN",
    "SLACK_SIGNING_SECRET",
  ]
}

# --- Read-only AWS role the task is allowed to assume (see aws_readonly_tools.py) ---

variable "aws_readonly_role_arn" {
  description = "ARN of the pre-existing read-only IAM role the task should be allowed to sts:AssumeRole into. Leave empty to skip granting assume-role permission."
  type        = string
  default     = ""
}

# --- Doc storage for SWARM_STANDARDS_DIR / SWARM_MODULES_DIR / SWARM_RUNBOOKS_DIR
# / SWARM_SKILLS_DIR: Fargate tasks have no persistent local disk, so these
# directories need to come from somewhere. Two options:
#   1. use_efs_docs = true (default): mounts an EFS volume at /data, which
#      you sync your docs into independently of deploys (e.g. a scheduled
#      sync job, or mount the same EFS elsewhere and edit directly).
#   2. use_efs_docs = false: bake the docs into the Docker image at build
#      time instead (COPY them in the Dockerfile) -- simpler, but means a
#      rebuild + redeploy every time a doc changes.

variable "use_efs_docs" {
  description = "Mount an EFS volume at /data for the doc directories, instead of baking them into the image"
  type        = bool
  default     = true
}

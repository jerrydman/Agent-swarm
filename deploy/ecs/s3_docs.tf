# Optional S3 bucket for the doc directories (security standards PDF,
# Terraform modules, runbooks, skills). sync_docs.py pulls everything under
# this bucket down to /data in the container at startup -- update the docs
# by uploading new objects and redeploying the service (force-new-deployment
# re-runs the sync), no image rebuild needed. See the repo's sync_docs.py
# and entrypoint.sh for the sync step itself.
#
# This composes with use_efs_docs: if both are on, the sync writes into the
# EFS-backed /data, so the EFS volume becomes a persisted cache of whatever
# was last synced from S3 rather than the thing you update directly.

variable "use_s3_docs" {
  description = "Create an S3 bucket for doc sync-in-at-startup (see sync_docs.py)"
  type        = bool
  default     = true
}

resource "aws_s3_bucket" "docs" {
  count = var.use_s3_docs ? 1 : 0

  bucket = "${var.name}-docs-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket_versioning" "docs" {
  count = var.use_s3_docs ? 1 : 0

  bucket = aws_s3_bucket.docs[0].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "docs" {
  count = var.use_s3_docs ? 1 : 0

  bucket                  = aws_s3_bucket.docs[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_iam_role_policy" "task_read_docs_bucket" {
  count = var.use_s3_docs ? 1 : 0

  name = "${var.name}-task-read-docs-bucket"
  role = aws_iam_role.task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [aws_s3_bucket.docs[0].arn]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["${aws_s3_bucket.docs[0].arn}/*"]
      }
    ]
  })
}

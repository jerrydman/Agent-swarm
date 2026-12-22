# Secrets Manager entries are created empty -- populate the actual values
# out-of-band (console, `aws secretsmanager put-secret-value`, or your
# existing secrets pipeline), not via a Terraform variable, so API keys and
# tokens never end up in state or a .tfvars file.

resource "aws_secretsmanager_secret" "app" {
  for_each = toset(var.secret_names)

  name                    = "${var.name}/${each.value}"
  recovery_window_in_days = 7
}

# Empty placeholder version so `terraform apply` succeeds on first run even
# before you've populated a real value. Lifecycle ignore_changes means
# Terraform won't stomp on the real value you set afterwards.
resource "aws_secretsmanager_secret_version" "app_placeholder" {
  for_each = toset(var.secret_names)

  secret_id     = aws_secretsmanager_secret.app[each.value].id
  secret_string = "REPLACE_ME"

  lifecycle {
    ignore_changes = [secret_string]
  }
}

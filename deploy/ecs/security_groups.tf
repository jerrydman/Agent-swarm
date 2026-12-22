resource "aws_security_group" "alb" {
  name        = "${var.name}-alb"
  description = "ALB for ${var.name} -- public HTTPS only (Slack's request origin IPs aren't fixed, so this stays open to 443 rather than an IP allowlist)"
  vpc_id      = var.vpc_id

  ingress {
    description = "HTTPS from anywhere (Slack)"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "service" {
  name        = "${var.name}-service"
  description = "ECS service for ${var.name} -- only reachable from the ALB"
  vpc_id      = var.vpc_id

  ingress {
    description     = "From ALB only"
    from_port       = 3000
    to_port         = 3000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }

  egress {
    description = "Outbound to Anthropic/Slack/Confluence APIs and AWS APIs (via NAT)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

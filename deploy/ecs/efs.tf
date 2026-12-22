# Optional EFS volume backing /data in the container, for the doc
# directories the swarm's tools search (standards, modules, runbooks,
# skills, proposals). Only created when var.use_efs_docs is true.

resource "aws_efs_file_system" "docs" {
  count = var.use_efs_docs ? 1 : 0

  creation_token = "${var.name}-docs"
  encrypted      = true

  tags = { Name = "${var.name}-docs" }
}

resource "aws_security_group" "efs" {
  count = var.use_efs_docs ? 1 : 0

  name        = "${var.name}-efs"
  description = "NFS from the ${var.name} ECS service only"
  vpc_id      = var.vpc_id

  ingress {
    description     = "NFS from ECS tasks"
    from_port       = 2049
    to_port         = 2049
    protocol        = "tcp"
    security_groups = [aws_security_group.service.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_efs_mount_target" "docs" {
  for_each = var.use_efs_docs ? toset(var.private_subnet_ids) : toset([])

  file_system_id  = aws_efs_file_system.docs[0].id
  subnet_id       = each.value
  security_groups = [aws_security_group.efs[0].id]
}

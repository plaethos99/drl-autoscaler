# AWS testbed: one load generator, up to two application boxes (vm, k8s) and a bucket for the results.
# Same machines as the hand-made setup in docs/DEPLOY.md. Nothing accepts connections from the internet unless
# dashboard_cidr is set: the boxes are controlled through AWS Systems Manager (testbed.sh).

data "aws_vpc" "default" {
  default = true
}

data "aws_ec2_instance_type_offerings" "app" {
  location_type = "availability-zone"
  filter {
    name   = "instance-type"
    values = [var.app_instance_type]
  }
}

data "aws_subnets" "usable" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
  filter {
    name   = "availability-zone"
    values = data.aws_ec2_instance_type_offerings.app.locations
  }
}

data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

locals {
  subnet_id = sort(data.aws_subnets.usable.ids)[0] # one zone for all boxes: short, equal network paths
  scripts   = "https://raw.githubusercontent.com/plaethos99/drl-autoscaler/${var.branch}/agent/scripts"

  setup = {
    vm  = "curl -fsSL ${local.scripts}/ec2-setup.sh | BRANCH=${var.branch} LOADGEN_HOST=${aws_instance.loadgen.private_ip} bash"
    k8s = "curl -fsSL ${local.scripts}/k8s-setup.sh | BRANCH=${var.branch} LOADGEN_HOST=${aws_instance.loadgen.private_ip} INSTALL_K3S_VERSION=${var.k3s_version} bash"
  }
}

# ---------------------------------------------------------------- network
resource "aws_security_group" "testbed" {
  name_prefix = "${var.project}-"
  description = "DRL autoscaler testbed: traffic between the boxes"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "app and load generator (8080, 8089)"
    protocol    = "tcp"
    from_port   = 0
    to_port     = 65535
    self        = true
  }

  dynamic "ingress" {
    for_each = var.dashboard_cidr == "" ? [] : [var.dashboard_cidr]
    content {
      description = "demo dashboard"
      protocol    = "tcp"
      from_port   = 8501
      to_port     = 8501
      cidr_blocks = [ingress.value]
    }
  }

  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }

  lifecycle {
    create_before_destroy = true
  }
}

# ---------------------------------------------------------------- results
resource "aws_s3_bucket" "results" {
  bucket_prefix = "${var.project}-results-"
  force_destroy = true # testbed.sh down downloads everything first
}

resource "aws_s3_bucket_public_access_block" "results" {
  bucket                  = aws_s3_bucket.results.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# ---------------------------------------------------------------- permissions of the boxes
resource "aws_iam_role" "box" {
  name_prefix = "${var.project}-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.box.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "box" {
  name = "save-results-and-stop"
  role = aws_iam_role.box.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.results.arn}/*"
      },
      {
        Effect    = "Allow"
        Action    = "ec2:StopInstances"
        Resource  = "*"
        Condition = { StringEquals = { "aws:ResourceTag/Project" = var.project } }
      },
    ]
  })
}

resource "aws_iam_instance_profile" "box" {
  name_prefix = "${var.project}-"
  role        = aws_iam_role.box.name
}

# ---------------------------------------------------------------- machines
resource "aws_instance" "loadgen" {
  ami                         = data.aws_ssm_parameter.ubuntu.insecure_value
  instance_type               = var.loadgen_instance_type
  subnet_id                   = local.subnet_id
  associate_public_ip_address = true # outbound only (packages, GitHub)
  vpc_security_group_ids      = [aws_security_group.testbed.id]
  iam_instance_profile        = aws_iam_instance_profile.box.name

  # APP_HOST is only Locust's default target: every test run sends the address of its own box.
  user_data = <<-EOT
    #!/bin/bash
    curl -fsSL ${local.scripts}/loadgen-setup.sh | BRANCH=${var.branch} APP_HOST=127.0.0.1 bash
  EOT

  root_block_device {
    volume_type = "gp3"
    volume_size = 8
    encrypted   = true
  }

  metadata_options {
    http_tokens = "required"
  }

  tags = { Name = "${var.project}-loadgen" }

  lifecycle {
    ignore_changes = [ami, user_data] # a newer Ubuntu image must not replace a box that holds results
  }
}

resource "aws_instance" "app" {
  for_each = var.boxes

  ami                                  = data.aws_ssm_parameter.ubuntu.insecure_value
  instance_type                        = var.app_instance_type
  subnet_id                            = local.subnet_id
  associate_public_ip_address          = true
  vpc_security_group_ids               = [aws_security_group.testbed.id]
  iam_instance_profile                 = aws_iam_instance_profile.box.name
  instance_initiated_shutdown_behavior = "stop" # run_suite.sh shuts the box down when the tests are done

  user_data = <<-EOT
    #!/bin/bash
    ${local.setup[each.key]}
  EOT

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  metadata_options {
    http_tokens = "required"
  }

  tags = { Name = "${var.project}-${each.key}" }

  lifecycle {
    ignore_changes = [ami, user_data]
  }
}

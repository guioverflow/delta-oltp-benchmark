terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "delta-oltp-bench" }
  }
}

resource "random_string" "suffix" {
  length  = 6
  upper   = false
  special = false
}

resource "random_password" "pg" {
  length           = 24
  special          = true
  override_special = "_-"
}

locals {
  az = "${var.region}${var.az_suffix}"
}

# ---------------------------------------------------------------------------
# Rede: VPC padrão da conta, sub-rede da zona escolhida
# ---------------------------------------------------------------------------
data "aws_vpc" "default" {
  default = true
}

data "aws_subnet" "az" {
  vpc_id            = data.aws_vpc.default.id
  availability_zone = local.az
  default_for_az    = true
}

resource "aws_security_group" "bench" {
  name   = "delta-oltp-bench-${random_string.suffix.result}"
  vpc_id = data.aws_vpc.default.id

  ingress {
    description = "SSH"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.my_ip]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "rds" {
  name   = "delta-oltp-rds-${random_string.suffix.result}"
  vpc_id = data.aws_vpc.default.id

  ingress {
    description     = "PostgreSQL a partir da instancia de benchmark"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.bench.id]
  }
}

# ---------------------------------------------------------------------------
# S3 para as tabelas Delta
# ---------------------------------------------------------------------------
resource "aws_s3_bucket" "delta" {
  bucket        = "delta-oltp-bench-${random_string.suffix.result}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "delta" {
  bucket                  = aws_s3_bucket.delta.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# ---------------------------------------------------------------------------
# IAM: a instância acessa só o bucket do experimento
# ---------------------------------------------------------------------------
resource "aws_iam_role" "bench" {
  name = "delta-oltp-bench-${random_string.suffix.result}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "s3" {
  name = "delta-bucket-access"
  role = aws_iam_role.bench.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.delta.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.delta.arn}/*"
      }
    ]
  })
}

resource "aws_iam_instance_profile" "bench" {
  name = "delta-oltp-bench-${random_string.suffix.result}"
  role = aws_iam_role.bench.name
}

# ---------------------------------------------------------------------------
# EC2 cliente
# ---------------------------------------------------------------------------
data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
}

resource "aws_key_pair" "bench" {
  key_name   = "delta-oltp-bench-${random_string.suffix.result}"
  public_key = file(pathexpand(var.ssh_public_key_path))
}

resource "aws_instance" "bench" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = var.instance_type
  subnet_id                   = data.aws_subnet.az.id
  vpc_security_group_ids      = [aws_security_group.bench.id]
  key_name                    = aws_key_pair.bench.key_name
  iam_instance_profile        = aws_iam_instance_profile.bench.name
  associate_public_ip_address = true
  user_data                   = file("${path.module}/cloud-init.yaml")

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
  }

  tags = { Name = "delta-oltp-bench" }
}

# ---------------------------------------------------------------------------
# RDS PostgreSQL, mesma zona da instância
# ---------------------------------------------------------------------------
resource "aws_db_instance" "pg" {
  identifier              = "delta-oltp-pg-${random_string.suffix.result}"
  engine                  = "postgres"
  engine_version          = var.pg_version
  instance_class          = var.db_instance_class
  allocated_storage       = 50
  storage_type            = "gp3"
  db_name                 = "ycsb"
  username                = "bench"
  password                = random_password.pg.result
  availability_zone       = local.az
  vpc_security_group_ids  = [aws_security_group.rds.id]
  publicly_accessible     = false
  multi_az                = false
  backup_retention_period = 0
  skip_final_snapshot     = true
  apply_immediately       = true
}

output "ssh" {
  value = "ssh ubuntu@${aws_instance.bench.public_ip}"
}

output "ec2_ip" {
  value = aws_instance.bench.public_ip
}

# Arquivo de ambiente para o benchmark. Gere com:
#   terraform output -raw bench_env > ../bench/bench.env
output "bench_env" {
  sensitive = true
  value     = <<-EOT
    export DELTA_S3_BUCKET=${aws_s3_bucket.delta.bucket}
    export AWS_REGION=${var.region}
    export PGHOST=${aws_db_instance.pg.address}
    export PGUSER=bench
    export PGPASSWORD='${random_password.pg.result}'
    export PGDATABASE=ycsb
    export PGSSLMODE=require
    export BENCH_ENV_DESC="aws ${local.az} ec2=${var.instance_type} rds=${var.db_instance_class} pg=${aws_db_instance.pg.engine_version_actual}"
  EOT
}

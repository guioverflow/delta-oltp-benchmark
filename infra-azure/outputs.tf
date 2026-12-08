output "ssh" {
  value = "ssh azureuser@${azurerm_public_ip.vm.ip_address}"
}

output "vm_ip" {
  value = azurerm_public_ip.vm.ip_address
}

# Arquivo de ambiente para o benchmark. Gere com:
#   terraform output -raw bench_env > ../bench/bench.env
output "bench_env" {
  sensitive = true
  value     = <<-EOT
    export AZURE_STORAGE_ACCOUNT_NAME=${azurerm_storage_account.sa.name}
    export AZURE_STORAGE_ACCOUNT_KEY=${azurerm_storage_account.sa.primary_access_key}
    export DELTA_CONTAINER=${azurerm_storage_container.delta.name}
    export PGHOST=${azurerm_postgresql_flexible_server.pg.fqdn}
    export PGUSER=bench
    export PGPASSWORD='${random_password.pg.result}'
    export PGDATABASE=${azurerm_postgresql_flexible_server_database.ycsb.name}
    export PGSSLMODE=require
    export BENCH_ENV_DESC="azure ${var.location} vm=${var.vm_size} pg=${var.pg_sku} pg${var.pg_version}"
  EOT
}

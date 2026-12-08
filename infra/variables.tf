variable "region" {
  description = "Região AWS"
  type        = string
  default     = "us-east-1"
}

variable "az_suffix" {
  description = "Letra da zona de disponibilidade usada pela EC2 e pelo RDS (ex.: a -> us-east-1a)"
  type        = string
  default     = "a"
}

variable "instance_type" {
  description = "Tipo da instância cliente (8 vCPUs para até 16 clientes)"
  type        = string
  default     = "m6i.2xlarge"
}

variable "db_instance_class" {
  description = "Classe da instância RDS"
  type        = string
  default     = "db.m6g.large"
}

variable "pg_version" {
  description = "Versão do PostgreSQL no RDS (só a versão principal: o RDS escolhe a menor mais recente)"
  type        = string
  default     = "16"
}

variable "ssh_public_key_path" {
  description = "Caminho da sua chave pública SSH"
  type        = string
  default     = "~/.ssh/id_rsa.pub"
}

variable "my_ip" {
  description = "Seu IP público em CIDR, para liberar SSH (ex.: 200.100.50.25/32). Descubra com: curl -s ifconfig.me"
  type        = string
}

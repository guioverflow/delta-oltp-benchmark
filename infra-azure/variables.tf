variable "subscription_id" {
  description = "ID da assinatura Azure (az account show --query id -o tsv)"
  type        = string
}

variable "location" {
  description = "Região. Se a assinatura de estudante recusar, tente outra (ex.: brazilsouth, eastus2, centralus)."
  type        = string
  default     = "eastus2"
}

variable "zone" {
  description = "Zona de disponibilidade usada pela VM e pelo PostgreSQL"
  type        = string
  default     = "1"
}

variable "vm_size" {
  description = "Tamanho da VM cliente. Assinaturas de estudante costumam ter cota baixa de vCPUs; D4s_v5 tem 4 vCPUs."
  type        = string
  default     = "Standard_D4s_v5"
}

variable "pg_sku" {
  description = "SKU do PostgreSQL Flexible Server"
  type        = string
  default     = "GP_Standard_D2ds_v5"
}

variable "pg_version" {
  description = "Versão do PostgreSQL"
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

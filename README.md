# Delta Lake como banco de dados de aplicações: experimento

Código, dados e *scripts* de conferência do artigo **"Delta Lake como Banco de Dados de Aplicações: Uma Avaliação sob Cargas Transacionais Concorrentes"** (Guilherme Matheus Alves, UFSC, 2026).

O experimento submete o Delta Lake (biblioteca `deltalake`/delta-rs 1.7.0) e o PostgreSQL 16 à mesma carga transacional, inspirada no YCSB, na AWS e na Azure, e mede latência, vazão, conflitos, abortos, o tempo de cada etapa das operações do Delta Lake e o efeito do acúmulo de arquivos.

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `infra/` | Terraform da AWS: EC2 (cliente), S3 (tabelas Delta), RDS PostgreSQL, na mesma zona |
| `infra-azure/` | Terraform da Azure: VM (cliente), ADLS Gen2, PostgreSQL Flexible Server com rede privada |
| `bench/bench.py` | Gerador de carga e medição (subcomandos `check`, `prepare`, `run`, `degrade`) |
| `bench/run_matrix.py` | Percorre a matriz de configurações, retomando de onde parou |
| `bench/overnight.sh` | Perfis completos de execução (`base`, `large`, `regiao`/`azure`) |
| `bench/ambiente.py` | Registra versões, configuração do PostgreSQL e RTT até o banco e o armazenamento |
| `bench/analyze.py` | Gera tabelas, figuras e resumos (percentis agrupados e IC 95%) |
| `ferramentas/` | União dos resultados, conferência dos números do artigo e comparação do gerador com o YCSB |
| `resultados/results_aws/` | Todas as 114 execuções na AWS (a rodada de 05/12 e a de 07/12), o experimento de acúmulo e o *log* da rodada |
| `resultados/results_azure/` | As 36 execuções na Azure, o experimento de acúmulo e o *log* da rodada |
| `resultados/results_v1/` | Cópia da primeira rodada na AWS (05/12), mantida como registro; suas execuções já estão em `results_aws/` |

## Origem do gerador de carga

O gerador foi escrito do zero em Python; nenhum código de terceiros foi copiado. Ele segue o algoritmo do [YCSB](https://github.com/brianfrankcooper/YCSB): distribuição Zipfian de Gray et al. (SIGMOD 1994), parâmetro 0,99, embaralhada pelo *hash* FNV-64. **Diferença conhecida:** o YCSB sorteia sobre 10¹⁰ posições antes de reduzi-las ao número de chaves; este gerador sorteia direto sobre as chaves. Isso eleva de 3,8% para 7,8% a fração de acessos à chave mais popular. O efeito sobre a disputa por arquivos é medido por `ferramentas/zipf_compara.py` (cerca de +3% com 10 arquivos e +70% com 100 arquivos).

## Reproduzir os experimentos

Pré-requisitos: Terraform ≥ 1.4, AWS CLI e/ou Azure CLI autenticados, uma chave SSH. Os comandos de Terraform são os mesmos no Windows (PowerShell) e no Linux.

**AWS**
```bash
cd infra
terraform init
terraform apply -var my_ip=SEU_IP/32
terraform output -raw bench_env > ../bench/bench.env
```

**Azure**
```bash
cd infra-azure
terraform init
terraform apply -var my_ip=SEU_IP/32 -var subscription_id=SUA_ASSINATURA -var location=centralus -var vm_size=Standard_D8s_v6 -var pg_sku=GP_Standard_D2ds_v5
terraform output -raw bench_env > ../bench/bench.env
```

**Na máquina cliente** (Ubuntu 24.04, criada pelo Terraform), copie a pasta `bench/` com o `bench.env` e rode:
```bash
cd bench
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
bash overnight.sh base      # AWS (no artigo); na Azure: bash overnight.sh azure
```
O primeiro passo de cada perfil é `bench.py check`: oito escritores concorrentes fazem dez inserções cada, e a rodada é abortada se alguma escrita se perder.

Ao terminar, copie `bench/results/` para o seu computador e destrua a infraestrutura com `terraform destroy` (mesmas variáveis do `apply`).

## Conferir os números do artigo

Requer Python 3.10+ com `pandas`, `numpy`, `matplotlib` e `deltalake` (ou `pip install -r bench/requirements.txt`).

Linux:
```bash
python ferramentas/unir_resultados.py
cd bench && BENCH_RESULTS=../resultados/unificado python analyze.py && cd ..
python ferramentas/confere_numeros.py resultados/unificado
python ferramentas/zipf_compara.py
```

Windows (PowerShell):
```powershell
python ferramentas\unir_resultados.py
cd bench; $env:BENCH_RESULTS = "..\resultados\unificado"; python analyze.py; cd ..
python ferramentas\confere_numeros.py resultados\unificado
python ferramentas\zipf_compara.py
```

Os percentis do artigo vêm de `pooled_summary.csv` e `breakdown_pooled.csv`, calculados sobre as amostras das repetições reunidas. Os arquivos `summary.csv` e `tabelas.tex` que acompanham os resultados brutos trazem a média dos percentis de cada repetição e não foram usados no artigo.

`confere_numeros.py` compara 72 valores citados no artigo com os recalculados a partir dos dados brutos, na mesma precisão em que aparecem no texto, confere em cada execução do Delta Lake que a versão final do log é igual às escritas confirmadas mais as versões da carga inicial e termina com `TUDO CONFERE` quando tudo bate.

## Formato dos dados

Cada execução gera `results/raw/<run_id>.csv.gz`, com uma linha por operação:
`client, t (s desde o início), op, latency_ms, ok, attempts, conflicts, error, service_ms, open_ms, query_ms, scan_ms, rewrite_ms, commit_ms`.
Os metadados de cada execução (configuração, ambiente, versões e contagens da tabela Delta) estão em `results/runs.jsonl`. O aquecimento (primeiros 20 s) é descartado na análise.

## Uso de inteligência artificial

O código foi escrito com o apoio do assistente Claude (Anthropic, modelo Claude Opus 5.5), e a implantação foi adequada com o apoio do Kiro (AWS, modelo Claude Sonnet 4.5), conforme a declaração no artigo. O autor revisou o código e conferiu os resultados.

## Licença

MIT (ver `LICENSE`).

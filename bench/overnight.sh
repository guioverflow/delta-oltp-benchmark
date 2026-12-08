#!/usr/bin/env bash
# Roteiro da madrugada. Uso, dentro do tmux, na pasta bench:
#   bash overnight.sh base     # AWS, mesmas máquinas do experimento original
#   bash overnight.sh large    # AWS, máquinas maiores
#   bash overnight.sh regiao   # outra região (AWS ou Azure), máquinas equivalentes às do base
# Tudo é retomável: se algo cair, rode o mesmo comando de novo.
set -u
PROFILE="${1:?informe o perfil: base, large ou azure}"
cd "$(dirname "$0")"
source bench.env
. .venv/bin/activate
LOG="overnight_${PROFILE}.log"
exec > >(tee -a "$LOG") 2>&1

echo "=== início do perfil ${PROFILE}: $(date) | ${BENCH_ENV_DESC:-}"

# Segurança: se commits concorrentes perderem escritas, nada mais roda.
if ! python bench.py check; then
  echo "=== CHECK FALHOU: perfil ${PROFILE} abortado em $(date)"
  exit 1
fi

# Etiqueta do ambiente e registro do ambiente (versões, configuração do PG, RTT de rede)
case "$PROFILE" in
  base)         ETIQUETA=base ;;
  large)        ETIQUETA=large ;;
  regiao|azure) ETIQUETA="$(echo "${BENCH_ENV_DESC:-sem-ambiente}" | awk '{print $1"-"$2}')" ;;
  *)            ETIQUETA="$PROFILE" ;;
esac
python ambiente.py "$ETIQUETA" || echo "=== aviso: registro do ambiente falhou (não impede o experimento)"

case "$PROFILE" in
  base)
    # 1. Calibração: confere se a infra recriada tem o desempenho da original
    BENCH_RESULTS=calib python bench.py run --system delta --mix A --clients 4 --rep 1
    BENCH_RESULTS=calib python bench.py run --system pg --mix A --clients 4 --rep 1
    BENCH_RESULTS=calib python analyze.py || true
    # 2. Mistura B (95% leitura)
    python run_matrix.py --mixes B
    # 3. Taxa de escrita controlada
    python run_matrix.py --skip-matrix --rates 0.5 1 2 4
    # 4. Tamanho do arquivo no Delta (1 mil e 100 mil linhas por arquivo)
    python run_matrix.py --systems delta --mixes A --clients 4 16 --rows-per-file 1000 100000
    # 5. Acúmulo de arquivos: chaves antigas e recentes, 3 repetições de 2.000 inserções
    #    (a 1ª repetição com chaves antigas já existe e é pulada)
    python run_matrix.py --skip-matrix --degrade --degrade-recent --degrade-reps 3
    # 6. Tabela de 1 milhão de linhas (2 repetições)
    python run_matrix.py --sizes 1000000 --reps 2
    ;;
  large)
    export BENCH_TAG=large
    python run_matrix.py --mixes A I B --clients 1 4 16 32
    # Acúmulo longo: 10 mil inserções, lendo chaves recém-inseridas
    python run_matrix.py --skip-matrix --degrade-recent --degrade-updates 10000
    ;;
  regiao|azure)
    # Replicação em outra região/nuvem: a mesma matriz do experimento original
    # (100 mil linhas, A e I, 1/4/16 clientes, 3 repetições de 120 s) + acúmulo de arquivos.
    # A etiqueta vem do próprio ambiente, ex.: aws-sa-east-1a, azure-brazilsouth
    export BENCH_TAG="$ETIQUETA"
    echo "=== etiqueta desta região: ${BENCH_TAG}"
    python run_matrix.py --mixes A I --clients 1 4 16
    python run_matrix.py --skip-matrix --degrade --degrade-recent
    ;;
  *)
    echo "perfil desconhecido: ${PROFILE}"; exit 1 ;;
esac

python ambiente.py "${ETIQUETA}-fim" || true   # rede de novo no fim: mudou durante o experimento?
python analyze.py || true
echo "=== fim do perfil ${PROFILE}: $(date)"

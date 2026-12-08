#!/usr/bin/env python3
"""Executa a matriz de experimentos. Retomável: execuções já feitas são puladas.

Escopo mínimo (padrão):
  python run_matrix.py

Ampliações (nada do que já rodou é refeito):
  python run_matrix.py --mixes B                          # mistura B (95% leitura, 5% atualização)
  python run_matrix.py --skip-matrix --rates 0.5 1 2 4    # taxa de escrita controlada (só atualizações)
  python run_matrix.py --skip-matrix --degrade            # acúmulo de arquivos, leitura de chaves antigas
  python run_matrix.py --skip-matrix --degrade-recent     # acúmulo de arquivos, leitura de chaves recém-inseridas
  python run_matrix.py --sizes 100000 1000000             # tabela de 1 milhão (bem mais lento no Delta)
  python run_matrix.py --systems delta --mixes A --clients 4 16 --rows-per-file 1000 100000   # tamanho de arquivo
  BENCH_TAG=large python run_matrix.py ...                # outro ambiente: a etiqueta vai no nome das execuções
"""
import argparse
import itertools
import subprocess
import sys
import time

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--systems", nargs="+", default=["delta", "pg"])
ap.add_argument("--sizes", nargs="+", type=int, default=[100_000])
ap.add_argument("--mixes", nargs="+", default=["A", "I"])
ap.add_argument("--clients", nargs="+", type=int, default=[1, 4, 16])
ap.add_argument("--reps", type=int, default=3)
ap.add_argument("--duration", type=int, default=120)
ap.add_argument("--warmup", type=int, default=20)
ap.add_argument("--rows-per-file", nargs="+", type=int, default=[10_000],
                help="linhas por arquivo no Delta (só afeta o Delta; o PostgreSQL ignora)")
ap.add_argument("--skip-matrix", action="store_true", help="não roda a matriz de malha fechada")
ap.add_argument("--rates", nargs="+", type=float, default=[], help="taxas-alvo (op/s) do experimento de taxa controlada")
ap.add_argument("--rate-mix", default="U", help="mistura usada nas taxas controladas (padrão: U, só atualizações)")
ap.add_argument("--rate-clients", type=int, default=4, help="clientes que dividem a taxa-alvo")
ap.add_argument("--degrade", action="store_true", help="acúmulo de arquivos lendo chaves antigas")
ap.add_argument("--degrade-recent", action="store_true", help="acúmulo de arquivos lendo chaves recém-inseridas")
ap.add_argument("--degrade-reps", type=int, default=1, help="repetições do teste de acúmulo")
ap.add_argument("--degrade-updates", type=int, default=2000, help="inserções acumuladas no teste de acúmulo")
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()


def call(cmd):
    print("$", " ".join(cmd), flush=True)
    if not a.dry_run:
        subprocess.run([sys.executable, "bench.py", *cmd], check=False)


t0 = time.time()
if "pg" in a.systems:
    for n in a.sizes:
        call(["prepare", "--rows", str(n)])

# Repetição no laço externo: espalha as repetições no tempo e reduz efeitos de "vizinhos barulhentos".
if not a.skip_matrix:
    for rep, n, mix, c, rpf, system in itertools.product(range(1, a.reps + 1), a.sizes, a.mixes, a.clients,
                                                         a.rows_per_file, a.systems):
        if system == "pg" and rpf != 10_000:
            continue                      # linhas por arquivo não se aplica ao PostgreSQL
        call(["run", "--system", system, "--mix", mix, "--clients", str(c), "--rows", str(n),
              "--rep", str(rep), "--duration", str(a.duration), "--warmup", str(a.warmup),
              "--rows-per-file", str(rpf)])

for rep, rate, system in itertools.product(range(1, a.reps + 1), a.rates, a.systems):
    call(["run", "--system", system, "--mix", a.rate_mix, "--clients", str(a.rate_clients), "--rows", str(a.sizes[0]),
          "--rep", str(rep), "--duration", str(a.duration), "--warmup", str(a.warmup), "--rate", f"{rate:g}"])

modes = ([[]] if a.degrade else []) + ([["--read-recent"]] if a.degrade_recent else [])
for rep, extra, system in itertools.product(range(1, a.degrade_reps + 1), modes, a.systems):
    call(["degrade", "--system", system, "--rows", str(a.sizes[0]), "--rep", str(rep),
          "--updates", str(a.degrade_updates), *extra])

print(f"Matriz concluída em {(time.time() - t0) / 60:.1f} min")

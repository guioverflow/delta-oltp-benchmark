"""Etapa 2: confere cada número citado no artigo contra os resultados.
Uso (na raiz do repositório, depois de unir_resultados.py e analyze.py):
    python ferramentas/confere_numeros.py resultados/unificado
Imprime: afirmação | valor no texto | valor recalculado | origem | OK?"""
import json, sys
from pathlib import Path
import numpy as np, pandas as pd

R = Path(sys.argv[1])
P = pd.read_csv(R / "pooled_summary.csv")
B = pd.read_csv(R / "breakdown_pooled.csv")
D = pd.read_csv(R / "degrade_summary.csv")
runs = pd.DataFrame([json.loads(l) for l in open(R / "runs.jsonl")])
runs["tag"] = runs.get("tag").fillna("base").replace("", "base")
for c, d in [("rate", 0.0), ("rows_per_file", 10000)]:
    runs[c] = runs[c].fillna(d) if c in runs else d

def p(tag, sysn, mix, cl, col, rows=100000, rpf=10000, rate=0.0):
    r = P[(P.tag == tag) & (P.system == sysn) & (P.mix == mix) & (P.clients == cl) & (P.rows == rows)
          & (P.rows_per_file == rpf) & (P.rate == rate)]
    return float(r.iloc[0][col]) if len(r) else np.nan

def b(tag, mix, cl, op, etapa, rows=100000, rpf=10000, rate=0.0):
    r = B[(B.tag == tag) & (B.mix == mix) & (B.clients == cl) & (B.op == op) & (B.etapa == etapa) & (B.rows == rows)
          & (B.rows_per_file == rpf) & (B.rate == rate)]
    return float(r.iloc[0].p50_ms) if len(r) else np.nan

AZ = "azure-centralus"
pg_dl = lambda tag, mix, cl, rows=100000: p(tag, "pg", mix, cl, "throughput_ops", rows) / p(tag, "delta", mix, cl, "throughput_ops", rows)
razoes = [pg_dl(t, m, c) for t in ("base", AZ) for m in "AI" for c in (1, 4, 16)]
razoes_b = [pg_dl("base", "B", c) for c in (1, 4, 16)]
cv = P.throughput_cv_pct
vers = runs[(runs.system == "delta") & (runs.mix == "A") & (runs.clients == 16) & (runs.rows == 100000) & (runs.rows_per_file == 10000) & (runs.rate == 0)]
versI = runs[(runs.system == "delta") & (runs.mix == "I") & (runs.clients == 16) & (runs.rows == 100000) & (runs.rows_per_file == 10000) & (runs.rate == 0)]
cps = lambda df, tag: df[df.tag == tag].delta_version.mean() / 140

C = [  # (afirmação, valor no texto, valor recalculado, origem, tolerância relativa)
 ("Razão PG/Delta, A e I: mínimo", 170, min(razoes), "pooled_summary throughput", .03),
 ("Razão PG/Delta, A e I: máximo", 1320, max(razoes), "pooled_summary throughput", .03),
 ("Razão PG/Delta, mistura B, 1 cliente", 3000, razoes_b[0], "pooled_summary throughput", .03),
 ("Razão PG/Delta, mistura B, 16 clientes", 920, razoes_b[2], "pooled_summary throughput", .03),
 ("CV vazão Delta < 13%", 13, cv[(P.system == "delta") & (P.rows == 100000) & (P.rows_per_file == 10000) & (P.rate == 0) & P.mix.isin(["A", "I"])].max(), "pooled_summary cv", 0),
 ("CV vazão PG < 5%", 5, cv[(P.system == "pg") & (P.rows == 100000) & (P.rate == 0) & P.mix.isin(["A", "I"])].max(), "pooled_summary cv", 0),
 ("Escritas Delta por config.: mínimo", 204, P[(P.system == "delta") & (P.rows == 100000) & (P.rows_per_file == 10000) & (P.rate == 0) & P.mix.isin(["A", "I"])][["update_n", "insert_n"]].max(axis=1).min(), "pooled_summary n", "eq"),
 ("Escritas Delta por config.: máximo", 4405, P[(P.system == "delta") & (P.rows == 100000) & (P.rows_per_file == 10000) & (P.rate == 0) & P.mix.isin(["A", "I"])][["update_n", "insert_n"]].max(axis=1).max(), "pooled_summary n", "eq"),
 ("p95 atualização AWS A 1 cliente (ms)", 1300, p("base", "delta", "A", 1, "update_p95_ms"), "pooled_summary", .05),
 ("Leitura 1 cliente, Delta: mínimo (ms)", 323, p(AZ, "delta", "A", 1, "read_p50_ms"), "pooled_summary", .01),
 ("Leitura 1 cliente, Delta: máximo (ms)", 657, p("base", "delta", "A", 1, "read_p50_ms"), "pooled_summary", .01),
 ("Escrita 1 cliente, Delta: mínimo (ms)", 268, p(AZ, "delta", "I", 1, "insert_p50_ms"), "pooled_summary", .01),
 ("Escrita 1 cliente, Delta: máximo (ms)", 1098, p("base", "delta", "A", 1, "update_p50_ms"), "pooled_summary", .01),
 ("Azure 1 cliente: abrir (ms)", 145, b(AZ, "A", 1, "update", "open_ms"), "breakdown_pooled", .02),
 ("Azure 1 cliente: localizar (ms)", 58, b(AZ, "A", 1, "update", "scan_ms"), "breakdown_pooled", .03),
 ("Azure 1 cliente: regravar (ms)", 374, b(AZ, "A", 1, "update", "rewrite_ms"), "breakdown_pooled", .02),
 ("Azure 1 cliente: confirmar (ms)", 61, b(AZ, "A", 1, "update", "commit_ms"), "breakdown_pooled", .03),
 ("Regravação 1 mil linhas/arq., AWS (ms)", 101, b("base", "A", 4, "update", "rewrite_ms", rpf=1000), "breakdown_pooled (4 clientes)", .03),
 ("Regravação 10 mil linhas/arq., AWS, 4 cl. (ms)", 430, b("base", "B", 4, "update", "rewrite_ms"), "breakdown_pooled (mistura B, 4 clientes)", .05),
 ("Regravação 10 mil linhas/arq., AWS, 1 cl. (ms)", 413, b("base", "B", 1, "update", "rewrite_ms"), "breakdown_pooled (mistura B, 1 cliente)", .01),
 ("Regravação 10 mil linhas/arq., Azure, 1 cl. (ms)", 374, b(AZ, "A", 1, "update", "rewrite_ms"), "breakdown_pooled", .01),
 ("Regravação 100 mil linhas/arq., AWS (ms)", 1678, b("base", "A", 4, "update", "rewrite_ms", rpf=100000), "breakdown_pooled (4 clientes)", .02),
 ("AWS: abrir (ms)", 395, b("base", "B", 1, "update", "open_ms"), "breakdown_pooled (mistura B, 1 cliente)", .02),
 ("AWS: confirmar (ms)", 138, b("base", "B", 1, "update", "commit_ms"), "breakdown_pooled (mistura B, 1 cliente)", .05),
 ("Razão PG/Delta, I, 1 cliente, AWS", 550, pg_dl("base", "I", 1), "pooled_summary", .03),
 ("Razão PG/Delta, I, 1 cliente, Azure", 180, pg_dl(AZ, "I", 1), "pooled_summary", .03),
 ("Confirmações/s, A, 16 cl., AWS", 4.3, cps(vers, "base"), "runs.jsonl delta_version/140 s", .05),
 ("Confirmações/s, A, 16 cl., Azure", 3.9, cps(vers, AZ), "runs.jsonl delta_version/140 s", .05),
 ("Confirmações/s, I, 16 cl., AWS", 6.4, cps(versI, "base"), "runs.jsonl delta_version/140 s", .05),
 ("Confirmações/s, I, 16 cl., Azure", 12.7, cps(versI, AZ), "runs.jsonl delta_version/140 s", .05),
 ("Conflitos A 4 cl. (%)", 17, 100 * p("base", "delta", "A", 4, "conflict_rate"), "pooled_summary", .05),
 ("Conflitos A 16 cl. AWS (%)", 55, 100 * p("base", "delta", "A", 16, "conflict_rate"), "pooled_summary", .02),
 ("Conflitos A 16 cl. Azure (%)", 54, 100 * p(AZ, "delta", "A", 16, "conflict_rate"), "pooled_summary", .02),
 ("p99 atualização 16 cl. AWS (s)", 12, p("base", "delta", "A", 16, "update_p99_ms") / 1000, "pooled_summary", .03),
 ("p99 atualização 16 cl. Azure (s)", 16, p(AZ, "delta", "A", 16, "update_p99_ms") / 1000, "pooled_summary", .03),
 ("Abortos A 16 cl. AWS (%)", 0.13, 100 * p("base", "delta", "A", 16, "abort_rate"), "pooled_summary", .1),
 ("Abortos A 16 cl. Azure (%)", 0.35, 100 * p(AZ, "delta", "A", 16, "abort_rate"), "pooled_summary", .1),
 ("p99 leitura 16 cl. Azure (s)", 5.7, p(AZ, "delta", "A", 16, "read_p99_ms") / 1000, "pooled_summary", .02),
 ("p99 leitura 16 cl. AWS (s)", 2.3, p("base", "delta", "A", 16, "read_p99_ms") / 1000, "pooled_summary", .02),
 ("Taxa 1/s: p50 (s)", 1.4, p("base", "delta", "U", 4, "update_p50_ms", rate=1.0) / 1000, "pooled_summary", .05),
 ("Taxa 2/s: p50 (s)", 3.2, p("base", "delta", "U", 4, "update_p50_ms", rate=2.0) / 1000, "pooled_summary", .03),
 ("Taxa 2/s: p99 (s)", 12, p("base", "delta", "U", 4, "update_p99_ms", rate=2.0) / 1000, "pooled_summary", .03),
 ("Taxa 4/s: p50 (s)", 55, p("base", "delta", "U", 4, "update_p50_ms", rate=4.0) / 1000, "pooled_summary", .03),
 ("Taxa ≤1/s: conflitos < 7%", 7, 100 * max(p("base", "delta", "U", 4, "conflict_rate", rate=r) for r in (0.5, 1.0)), "pooled_summary", 0),
 ("Capacidade malha fechada A 4 cl. (op/s)", 3.8, p("base", "delta", "A", 4, "throughput_ops"), "pooled_summary", .02),
 ("1 mil linhas/arq.: conflitos 4 cl. (%)", 3.7, 100 * p("base", "delta", "A", 4, "conflict_rate", rpf=1000), "pooled_summary", .05),
 ("1 mil linhas/arq.: conflitos 16 cl. (%)", 21, 100 * p("base", "delta", "A", 16, "conflict_rate", rpf=1000), "pooled_summary", .05),
 ("1 arquivo: conflitos 16 cl. (%)", 92, 100 * p("base", "delta", "A", 16, "conflict_rate", rpf=100000), "pooled_summary", .02),
 ("1 arquivo: abortos 16 cl. (%)", 46, 100 * p("base", "delta", "A", 16, "abort_rate", rpf=100000), "pooled_summary", .03),
 ("1 milhão: conflitos 16 cl. (%)", 15, 100 * p("base", "delta", "A", 16, "conflict_rate", rows=1000000), "pooled_summary", .05),
 ("1 milhão: vazão 16 cl. (op/s)", 10.3, p("base", "delta", "A", 16, "throughput_ops", rows=1000000), "pooled_summary", .02),
 ("1 milhão: leitura 1 cl. (ms)", 811, p("base", "delta", "A", 1, "read_p50_ms", rows=1000000), "pooled_summary", .02),
 ("Mistura B: vazão 16 cl. (op/s)", 20.8, p("base", "delta", "B", 16, "throughput_ops"), "pooled_summary", .02),
 ("Mistura B: conflitos 16 cl. (%)", 11, 100 * p("base", "delta", "B", 16, "conflict_rate"), "pooled_summary", .05),
 ("Mistura B: leitura PG 16 cl. (ms)", 0.68, p("base", "pg", "B", 16, "read_p50_ms"), "pooled_summary", .03),
]
ok_all = True
for nome, txt, calc, origem, tol in C:
    if tol == "eq":  # valor exato
        ok = round(calc) == txt
    elif tol == 0:   # limite superior: o valor calculado precisa ficar abaixo do citado
        ok = calc < txt
    else:
        ok = abs(calc - txt) <= tol * abs(txt) + 1e-9
    ok_all &= bool(ok)
    print(f"{'OK ' if ok else 'XX '} {nome:44s} texto={txt:<8} dados={calc:<10.4g} [{origem}]")
print("\nAcúmulo (degrade_summary):")
print(D.to_string(index=False))
print("\nTUDO CONFERE" if ok_all else "\nHÁ DIVERGÊNCIAS (XX)")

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
import glob

def janela(pad):
    """Escritas confirmadas por segundo na janela de medição (20 a 140 s), média das repetições."""
    v = []
    for f in glob.glob(str(R / "raw" / pad)):
        d = pd.read_csv(f, usecols=["t", "op", "ok"])
        v.append(len(d[(d.op != "read") & (d.ok == 1) & (d.t >= 20) & (d.t < 140)]) / 120)
    return float(np.mean(v)) if v else np.nan

def servido(pad, ini=40, fim=200):
    """Atualizações concluídas por segundo entre ini e fim s (taxa controlada), média das repetições."""
    v = []
    for f in glob.glob(str(R / "raw" / pad)):
        d = pd.read_csv(f, usecols=["t", "latency_ms"])
        fim_op = d.t + d.latency_ms / 1000
        v.append(((fim_op > ini) & (fim_op < fim)).sum() / (fim - ini))
    return float(np.mean(v)) if v else np.nan

def fim_fila(pad):
    v = []
    for f in glob.glob(str(R / "raw" / pad)):
        d = pd.read_csv(f, usecols=["t", "latency_ms"])
        v.append((d.t + d.latency_ms / 1000).max())
    return float(np.mean(v)) if v else np.nan

def servico(rate):
    fs = glob.glob(str(R / "raw" / f"delta_U_c4_n100000_q{rate:g}_r*.csv.gz"))
    return float(pd.concat([pd.read_csv(f, usecols=["service_ms"]) for f in fs]).service_ms.median()) if fs else np.nan

def aberturas(pad, lo, hi=None):
    x = pd.concat([pd.read_csv(f, usecols=["open_ms"]) for f in glob.glob(str(R / "raw" / pad))]).open_ms.dropna()
    return 100 * float(((x > lo) & (x <= (hi if hi else np.inf))).mean())

def acumulo(pad, n):
    d = pd.concat([pd.read_csv(f) for f in glob.glob(str(R / "degrade" / pad))])
    return float(d[(d.op == "read") & (d.n_updates == n)].latency_ms.median())

AWS_A16, AZ_A16 = "delta_A_c16_n100000_r[0-9].csv.gz", "delta_A_c16_n100000_r[0-9]_azure-centralus.csv.gz"
AWS_I16, AZ_I16 = "delta_I_c16_n100000_r[0-9].csv.gz", "delta_I_c16_n100000_r[0-9]_azure-centralus.csv.gz"
DEG_AWS = "degrade_delta_insert_n100000.csv degrade_delta_insert_n100000_r2.csv degrade_delta_insert_n100000_r3.csv"
deg_aws = lambda n: float(pd.concat([pd.read_csv(R / "degrade" / f) for f in DEG_AWS.split()]).query("op == 'read' and n_updates == @n").latency_ms.median())
cresc = [p(t, "delta", m, 16, "throughput_ops") / p(t, "delta", m, 1, "throughput_ops") for t in ("base", AZ) for m in "AI"]
# Toda escrita confirmada ocupa uma versão: versão final = escritas confirmadas + versões da carga inicial.

C = [  # (afirmação, valor no texto, valor recalculado, origem, tolerância relativa)
 ("Razão PG/Delta, A e I: mínimo", 170, min(razoes), "pooled_summary throughput", .03),
 ("Razão PG/Delta, A e I: máximo", 1320, max(razoes), "pooled_summary throughput (texto: 3 algarismos)", ("sig", 3)),
 ("Razão PG/Delta, mistura B, 1 cliente", 3000, razoes_b[0], "pooled_summary throughput (texto: 2 algarismos)", ("sig", 2)),
 ("Razão PG/Delta, mistura B, 16 clientes", 920, razoes_b[2], "pooled_summary throughput (texto: 2 algarismos)", ("sig", 2)),
 ("CV vazão Delta < 13%", 13, cv[(P.system == "delta") & (P.rows == 100000) & (P.rows_per_file == 10000) & (P.rate == 0) & P.mix.isin(["A", "I"])].max(), "pooled_summary cv", 0),
 ("CV vazão PG < 5%", 5, cv[(P.system == "pg") & (P.rows == 100000) & (P.rate == 0) & P.mix.isin(["A", "I"])].max(), "pooled_summary cv", 0),
 ("Escritas Delta por config.: mínimo", 204, P[(P.system == "delta") & (P.rows == 100000) & (P.rows_per_file == 10000) & (P.rate == 0) & P.mix.isin(["A", "I"])][["update_n", "insert_n"]].max(axis=1).min(), "pooled_summary n", "eq"),
 ("Escritas Delta por config.: máximo", 4405, P[(P.system == "delta") & (P.rows == 100000) & (P.rows_per_file == 10000) & (P.rate == 0) & P.mix.isin(["A", "I"])][["update_n", "insert_n"]].max(axis=1).max(), "pooled_summary n", "eq"),
 ("p95 atualização AWS A 1 cliente (s)", 1.3, p("base", "delta", "A", 1, "update_p95_ms") / 1000, "pooled_summary", .05),
 ("Leitura 1 cliente, Delta: mínimo (ms)", 323, p(AZ, "delta", "A", 1, "read_p50_ms"), "pooled_summary", .01),
 ("Leitura 1 cliente, Delta: máximo (ms)", 657, p("base", "delta", "A", 1, "read_p50_ms"), "pooled_summary", .01),
 ("Escrita 1 cliente, Delta: mínimo (ms)", 268, p(AZ, "delta", "I", 1, "insert_p50_ms"), "pooled_summary", .01),
 ("Escrita 1 cliente, Delta: máximo (ms)", 1098, p("base", "delta", "A", 1, "update_p50_ms"), "pooled_summary", .01),
 ("Azure 1 cliente: abrir (ms)", 145, b(AZ, "A", 1, "update", "open_ms"), "breakdown_pooled", .02),
 ("Azure 1 cliente: localizar (ms)", 58, b(AZ, "A", 1, "update", "scan_ms"), "breakdown_pooled", .03),
 ("Azure 1 cliente: regravar (ms)", 374, b(AZ, "A", 1, "update", "rewrite_ms"), "breakdown_pooled", .02),
 ("Azure 1 cliente: confirmar (ms)", 61, b(AZ, "A", 1, "update", "commit_ms"), "breakdown_pooled", .03),
 ("Regravação 1 mil linhas/arq., AWS (ms)", 101, b("base", "A", 4, "update", "rewrite_ms", rpf=1000), "breakdown_pooled (4 clientes)", .03),
 ("Regravação 10 mil linhas/arq., AWS, 4 cl. (ms)", 418, b("base", "B", 4, "update", "rewrite_ms"), "breakdown_pooled (mistura B, 4 clientes)", .05),
 ("Regravação 10 mil linhas/arq., AWS, 1 cl. (ms)", 413, b("base", "B", 1, "update", "rewrite_ms"), "breakdown_pooled (mistura B, 1 cliente)", .01),
 ("Regravação 10 mil linhas/arq., Azure, 1 cl. (ms)", 374, b(AZ, "A", 1, "update", "rewrite_ms"), "breakdown_pooled", .01),
 ("Regravação 100 mil linhas/arq., AWS (ms)", 1678, b("base", "A", 4, "update", "rewrite_ms", rpf=100000), "breakdown_pooled (4 clientes)", .02),
 ("AWS: abrir (ms)", 395, b("base", "B", 1, "update", "open_ms"), "breakdown_pooled (mistura B, 1 cliente)", .02),
 ("AWS: confirmar (ms)", 138, b("base", "B", 1, "update", "commit_ms"), "breakdown_pooled (mistura B, 1 cliente)", .05),
 ("Confirmações/s na janela, A, 16 cl., AWS", 4.1, janela(AWS_A16), "raw, escritas ok entre 20 e 140 s", .02),
 ("Confirmações/s na janela, A, 16 cl., Azure", 3.6, janela(AZ_A16), "raw, escritas ok entre 20 e 140 s", .02),
 ("Confirmações/s na janela, I, 16 cl., AWS", 6.2, janela(AWS_I16), "raw, escritas ok entre 20 e 140 s", .02),
 ("Confirmações/s na janela, I, 16 cl., Azure", 12.2, janela(AZ_I16), "raw, escritas ok entre 20 e 140 s", .02),
 ("Crescimento da vazão 1->16 cl.: mínimo", 3.4, min(cresc), "pooled_summary", .02),
 ("Crescimento da vazão 1->16 cl.: máximo", 7.7, max(cresc), "pooled_summary", .02),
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
 ("Capacidade: concluídas/s com 4/s oferecidas", 2.3, servido("delta_U_c4_n100000_q4_r*.csv.gz"), "raw, conclusões entre 40 e 200 s", .03),
 ("2/s em relação à capacidade (%)", 86, 100 * 2 / servido("delta_U_c4_n100000_q4_r*.csv.gz"), "raw", .02),
 ("Fila de 4/s esvaziada após (s)", 250, fim_fila("delta_U_c4_n100000_q4_r*.csv.gz"), "raw, última conclusão (texto: cerca de, 2 algarismos)", ("sig", 2)),
 ("Tempo de serviço: mínimo (s)", 1.2, min(servico(r) for r in (0.5, 1, 2, 4)) / 1000, "raw service_ms", .05),
 ("Tempo de serviço: máximo (s)", 1.3, max(servico(r) for r in (0.5, 1, 2, 4)) / 1000, "raw service_ms", .05),
 ("Azure 16 cl.: aberturas > 2 s (%)", 12, aberturas(AZ_A16, 2000), "raw open_ms", .05),
 ("Azure 16 cl.: aberturas de 4,5 a 5,5 s (%)", 10, aberturas(AZ_A16, 4500, 5500), "raw open_ms", .05),
 ("Acúmulo AWS: leitura após 100 inserções (ms)", 671, deg_aws(100), "degrade, 3 repetições", .01),
 ("Acúmulo AWS: leitura ao final (ms)", 680, deg_aws(2000), "degrade, 3 repetições", .01),
 ("Acúmulo Azure: leitura após 100 inserções (ms)", 323, acumulo("degrade_delta_insert_n100000_azure-centralus.csv", 100), "degrade", .01),
 ("Acúmulo Azure: leitura ao final (ms)", 346, acumulo("degrade_delta_insert_n100000_azure-centralus.csv", 2000), "degrade", .01),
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
def casas(txt, sig=None):
    """Casas decimais para arredondar o valor recalculado com a precisão do texto.
    Por padrão, todos os algarismos do valor citado são significativos (zeros finais
    incluídos). Quando o texto arredonda de propósito (por exemplo, "3.000 vezes"),
    a entrada informa os algarismos significativos em ("sig", n)."""
    from math import floor, log10
    t = str(abs(txt))
    if sig is None:
        sig = len(t.replace(".", "").lstrip("0")) if "." in t else len(t.lstrip("-"))
    return sig - 1 - floor(log10(abs(txt)))

def espera_1s():
    fs = glob.glob(str(R / "raw" / "delta_U_c4_n100000_q1_r*.csv.gz"))
    d = pd.concat([pd.read_csv(f, usecols=["t", "latency_ms", "service_ms"]) for f in fs])
    d = d[(d.t >= 20) & (d.t < 140)]
    return 100 * float(((d.latency_ms - d.service_ms) > 100).mean())

def recentes(pads):
    d = pd.concat([pd.read_csv(R / "degrade" / f) for f in pads.split()])
    r = d[d.op == "read"].groupby("n_updates").latency_ms.median()
    return 100 * float(r.loc[2000] / r.loc[100] - 1)

C += [
 ("Taxa 1/s: esperas > 100 ms (%)", 31, espera_1s(), "raw, latência menos serviço", 0.05),
 ("Taxa 1/s: p99 (s)", 5.5, p("base", "delta", "U", 4, "update_p99_ms", rate=1.0) / 1000, "pooled_summary", .05),
 ("Azure: confirmar, 4 cl. (ms)", 148, b(AZ, "A", 4, "update", "commit_ms"), "breakdown_pooled", .02),
 ("Azure: confirmar, 16 cl. (ms)", 223, b(AZ, "A", 16, "update", "commit_ms"), "breakdown_pooled", .02),
 ("Chaves recentes AWS, 100->2000 (%)", 4, recentes("degrade_delta_insert_n100000_recent.csv degrade_delta_insert_n100000_recent_r2.csv degrade_delta_insert_n100000_recent_r3.csv"), "degrade", .05),
 ("Chaves recentes Azure, 100->2000 (%)", 29, recentes("degrade_delta_insert_n100000_recent_azure-centralus.csv"), "degrade", .05),
]
def amostras_acima_p95():
    fs = glob.glob(str(R / "raw" / "delta_A_c1_n100000_r[0-9].csv.gz"))
    d = pd.concat([pd.read_csv(f, usecols=["t", "op", "ok", "latency_ms"]) for f in fs])
    u = d[(d.op == "update") & (d.ok == 1) & (d.t >= 20) & (d.t < 140)].latency_ms
    return int((u > u.quantile(0.95)).sum())

def espera_mediana_1s():
    fs = glob.glob(str(R / "raw" / "delta_U_c4_n100000_q1_r*.csv.gz"))
    d = pd.concat([pd.read_csv(f, usecols=["t", "latency_ms", "service_ms"]) for f in fs])
    d = d[(d.t >= 20) & (d.t < 140)]
    return float((d.latency_ms - d.service_ms).median())

def pg_leitura_max():
    v = []
    for pads in (["degrade_pg_insert_n100000.csv", "degrade_pg_insert_n100000_r2.csv", "degrade_pg_insert_n100000_r3.csv"],
                 ["degrade_pg_insert_n100000_recent.csv", "degrade_pg_insert_n100000_recent_r2.csv", "degrade_pg_insert_n100000_recent_r3.csv"],
                 ["degrade_pg_insert_n100000_azure-centralus.csv"], ["degrade_pg_insert_n100000_recent_azure-centralus.csv"]):
        d = pd.concat([pd.read_csv(R / "degrade" / f) for f in pads])
        v.append(d[d.op == "read"].groupby("n_updates").latency_ms.median().max())
    return float(max(v))

pg_var = [100 * (p("base", "pg", m, c, "throughput_ops", rows=1000000) / p("base", "pg", m, c, "throughput_ops") - 1) for m in "AI" for c in (1, 4, 16)]
pg_esc1 = [p(t, "pg", "A", 1, "update_p50_ms") for t in ("base", AZ)] + [p(t, "pg", "I", 1, "insert_p50_ms") for t in ("base", AZ)]
etapas = [b(AZ, "A", 1, "update", e) for e in ("open_ms", "scan_ms", "rewrite_ms", "commit_ms")]

C += [
 ("Escrita 1 cliente, PG: mínimo (ms)", 1.1, min(pg_esc1), "pooled_summary", .05),
 ("Escrita 1 cliente, PG: máximo (ms)", 1.5, max(pg_esc1), "pooled_summary", .05),
 ("Azure 1 cl.: regravação / soma das etapas (%)", 59, 100 * etapas[2] / sum(etapas), "breakdown_pooled", .05),
 ("Azure 1 cl.: abrir + confirmar / soma (%)", 32, 100 * (etapas[0] + etapas[3]) / sum(etapas), "breakdown_pooled", .05),
 ("AWS A 1 cl.: amostras acima do p95", 10, amostras_acima_p95(), "raw (texto: cerca de dez)", ("sig", 1)),
 ("Vazão PG 1 milhão vs 100 mil: mínimo (%)", -1.6, min(pg_var), "pooled_summary", .05),
 ("Vazão PG 1 milhão vs 100 mil: máximo (%)", 3.0, max(pg_var), "pooled_summary", .05),
 ("Acúmulo PG: leitura mediana < 0,25 ms", 0.25, pg_leitura_max(), "degrade, todas as medições", 0),
 ("Taxa 1/s: espera mediana < 1 ms", 1, espera_mediana_1s(), "raw, latência menos serviço", 0),
]

ok_all = True
cf = []
for _, r in runs[runs.system == "delta"].dropna(subset=["delta_version"]).iterrows():
    f = R / "raw" / (r.run_id + ("_" + r.tag if r.tag != "base" and not r.run_id.endswith(r.tag) else "") + ".csv.gz")
    if f.exists():
        d = pd.read_csv(f, usecols=["op", "ok"])
        carga = int(r.rows // r.rows_per_file) - 1  # a carga cria uma versão por arquivo, a partir da versão 0
        cf.append(int(r.delta_version) - carga == int(((d.op != "read") & (d.ok == 1)).sum()))
print(f"Versão final = escritas confirmadas + versões da carga em {sum(cf)} de {len(cf)} execuções do Delta Lake")
ok_all &= bool(cf) and all(cf)
for nome, txt, calc, origem, tol in C:
    if tol == "eq":  # valor exato
        ok = round(calc) == txt
    elif tol == 0:   # limite superior: o valor calculado precisa ficar abaixo do citado
        ok = calc < txt
    else:
        sig = tol[1] if isinstance(tol, tuple) else None
        ok = round(calc, casas(txt, sig)) == txt  # mesma precisão do texto
    ok_all &= bool(ok)
    print(f"{'OK ' if ok else 'XX '} {nome:44s} texto={txt:<8} dados={calc:<10.4g} [{origem}]")
print("\nAcúmulo (degrade_summary):")
print(D.to_string(index=False))
print("\nTUDO CONFERE" if ok_all else "\nHÁ DIVERGÊNCIAS (XX)")

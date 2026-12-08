#!/usr/bin/env python3
"""Agrega os resultados e gera tabelas e gráficos para o artigo.

  python analyze.py                 # lê results/, escreve results/summary.csv, results/figs/*.pdf|png
"""
import itertools
import re
import json
import os
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

RES = Path(os.environ.get("BENCH_RESULTS", "results"))
FIGS = RES / "figs"
LABEL = {"delta": "Delta Lake", "pg": "PostgreSQL"}
COLOR = {"delta": "#2a6fdb", "pg": "#d9822b"}
MARK = {"delta": "o", "pg": "s"}


def envname(tag: str) -> str:
    """Nome legível do ambiente para legendas."""
    if tag == "base":
        return "AWS"
    if tag == "large":
        return "AWS (maior)"
    cloud, _, region = tag.partition("-")
    return f"{'Azure' if cloud == 'azure' else cloud.upper()} {region}".strip()
OPNAME = {"read": "leitura", "update": "atualização", "insert": "inserção"}
BREAKDOWN = ["open_ms", "query_ms", "scan_ms", "rewrite_ms", "commit_ms"]
BKNAME = {"open_ms": "abrir tabela (log)", "query_ms": "consulta", "scan_ms": "localizar arquivo",
          "rewrite_ms": "reescrever arquivo", "commit_ms": "confirmar no log"}


def load_runs() -> pd.DataFrame:
    metas = [json.loads(l) for l in open(RES / "runs.jsonl")]
    # Se uma execução foi refeita (--force), vale a última.
    df = pd.DataFrame(metas).drop_duplicates("run_id", keep="last").set_index("run_id")
    if "rate" not in df:
        df["rate"] = 0.0
    df["rate"] = df["rate"].fillna(0.0)        # execuções antigas: malha fechada
    for col, default in [("rows_per_file", 10_000), ("tag", "")]:
        if col not in df:
            df[col] = default
        df[col] = df[col].fillna(default)
    df["tag"] = df["tag"].replace("", "base")   # ambiente original
    return df


T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}  # t de Student, 95%
POOL_KEYS = ["tag", "system", "rows", "rows_per_file", "mix", "clients", "rate"]
SAMPLES = {}   # amostras de latência de todas as execuções (para percentis agrupados entre repetições)


def per_run(runs: pd.DataFrame) -> pd.DataFrame:
    out = []
    for run_id, m in runs.iterrows():
        f = RES / "raw" / f"{run_id}.csv.gz"
        if not f.exists():
            continue
        df = pd.read_csv(f, keep_default_na=False)
        df = df[(df.t >= m.warmup_s) & (df.t < m.warmup_s + m.duration_s)]   # descarta o aquecimento
        ok = df[df.ok == 1]
        writes = df[df.op != "read"]
        key = tuple(int(m[k]) if k in ("rows", "rows_per_file", "clients") else m[k] for k in POOL_KEYS)
        slot = SAMPLES.setdefault(key, {})
        for op, g in ok.groupby("op"):                 # só arrays float32: cabe na memória mesmo com milhões de linhas
            slot.setdefault((op, "latency_ms"), []).append(g.latency_ms.to_numpy(np.float32))
            if m.system == "delta":
                for b in BREAKDOWN:
                    if b in g:
                        slot.setdefault((op, b), []).append(pd.to_numeric(g[b], errors="coerce").to_numpy(np.float32))
        base = {"run_id": run_id, "system": m.system, "mix": m.mix, "clients": m.clients, "rows": m.rows,
                "rate": m.rate, "rows_per_file": int(m.rows_per_file), "tag": m.tag, "env": m.env, "rep": m.rep, "throughput_ops": len(ok) / m.duration_s,
                "ops_total": len(df), "ops_failed": int((df.ok == 0).sum()),
                "write_attempts": int(writes.attempts.sum()), "write_conflicts": int(writes.conflicts.sum()),
                "conflict_rate": writes.conflicts.sum() / writes.attempts.sum() if len(writes) else np.nan,
                "abort_rate": (writes.ok == 0).mean() if len(writes) else np.nan}
        for col in ["delta_active_files", "delta_log_files", "delta_log_bytes", "delta_version"]:
            base[col] = m.get(col, np.nan)
        for op in ["read", "update", "insert"]:
            lat = ok[ok.op == op].latency_ms
            base[f"{op}_n"] = len(lat)
            base[f"{op}_p50_ms"] = lat.quantile(0.50) if len(lat) else np.nan
            base[f"{op}_p99_ms"] = lat.quantile(0.99) if len(lat) else np.nan
            if "service_ms" in ok and len(lat):      # tempo de execução, sem a espera na fila (taxa controlada)
                base[f"{op}_service_p50_ms"] = pd.to_numeric(ok[ok.op == op].service_ms, errors="coerce").median()
            for b in BREAKDOWN:                       # decomposição média do tempo (só Delta, execuções novas)
                if b in ok and len(lat):
                    v = pd.to_numeric(ok[ok.op == op][b], errors="coerce")
                    if v.notna().any():
                        base[f"{op}_{b}"] = v.mean()
        out.append(base)
    return pd.DataFrame(out)


def aggregate(pr: pd.DataFrame) -> pd.DataFrame:
    keys = ["tag", "system", "rows", "rows_per_file", "mix", "clients", "rate"]
    num = [c for c in pr.columns if c not in keys + ["run_id", "rep", "env"]]
    g = pr.groupby(keys)[num]
    agg = g.mean().add_suffix("")
    std = g.std().add_suffix("_std")
    agg = agg.join(std[[f"{c}_std" for c in ["throughput_ops", "update_p50_ms", "update_p99_ms",
                                               "read_p50_ms", "read_p99_ms", "insert_p50_ms",
                                               "insert_p99_ms", "conflict_rate"] if f"{c}_std" in std]])
    agg["reps"] = g.size()
    return agg.reset_index()


def pooled_summary(pr: pd.DataFrame):
    """Vazão: média e IC 95% entre repetições. Latência: percentis calculados sobre todas as
    amostras das repetições juntas (e não média dos percentis de cada repetição)."""
    if not SAMPLES:
        return None
    keys = POOL_KEYS
    rows, brk = [], []
    for k, g in pr.groupby(keys):
        n = len(g); mu = g.throughput_ops.mean(); sd = g.throughput_ops.std(ddof=1) if n > 1 else np.nan
        r = dict(zip(keys, k), reps=n, throughput_ops=mu,
                 throughput_ic95=T95.get(n - 1, 1.96) * sd / np.sqrt(n) if n > 1 else np.nan,
                 throughput_cv_pct=100 * sd / mu if n > 1 and mu else np.nan,
                 conflict_rate=g.conflict_rate.mean(), abort_rate=g.abort_rate.mean())
        slot = SAMPLES.get(tuple(k), {})
        for op in ["read", "update", "insert"]:
            v = np.concatenate(slot[(op, "latency_ms")]) if (op, "latency_ms") in slot else np.array([])
            r[f"{op}_n"] = len(v)
            for q in (50, 95, 99):
                r[f"{op}_p{q}_ms"] = float(np.quantile(v, q / 100)) if len(v) else np.nan
            for b in BREAKDOWN:
                if (op, b) in slot:
                    x = np.concatenate(slot[(op, b)]); x = x[~np.isnan(x)]
                    if len(x):
                        brk.append(dict(zip(keys, k), op=op, etapa=b, n=len(x), p50_ms=float(np.median(x)),
                                        p90_ms=float(np.quantile(x, .9)), p99_ms=float(np.quantile(x, .99)),
                                        media_ms=float(x.mean())))
        rows.append(r)
    out = pd.DataFrame(rows)
    out.to_csv(RES / "pooled_summary.csv", index=False)
    if brk:
        pd.DataFrame(brk).to_csv(RES / "breakdown_pooled.csv", index=False)
    return out


def plot_metric(agg, rows, mix, ycol, ylabel, fname, logy=True):
    sub = agg[(agg.rows == rows) & (agg.mix == mix)]
    if sub.empty or sub[ycol].isna().all():
        return
    fig, ax = plt.subplots(figsize=(3.4, 2.4))
    for sysname, d in sub.groupby("system"):
        d = d.sort_values("clients")
        err = d.get(f"{ycol}_std")
        ax.errorbar(d.clients, d[ycol], yerr=err, label=LABEL[sysname], color=COLOR[sysname],
                    marker=MARK[sysname], capsize=3, linewidth=1.5)
    ax.set_xscale("log", base=2)
    ax.set_xticks(sorted(sub.clients.unique()))
    ax.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    if logy:
        ax.set_yscale("log")
    ax.set_xlabel("Clientes concorrentes")
    ax.set_ylabel(ylabel)
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(FIGS / f"{fname}.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)


def plot_conflicts(agg, rows, sfx=""):
    sub = agg[(agg.rows == rows) & (agg.system == "delta")]
    if sub.empty:
        return
    fig, ax = plt.subplots(figsize=(3.4, 2.4))
    for mix, d in sub.groupby("mix"):
        d = d.sort_values("clients")
        ax.errorbar(d.clients, 100 * d.conflict_rate, yerr=100 * d.get("conflict_rate_std", 0),
                    marker="o", capsize=3, label=f"Mistura {mix}")
    ax.set_xscale("log", base=2)
    ax.set_xticks(sorted(sub.clients.unique()))
    ax.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax.set_xlabel("Clientes concorrentes")
    ax.set_ylabel("Tentativas com conflito (%)")
    ax.grid(True, alpha=0.3)
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(FIGS / f"conflitos_delta_n{rows}{sfx}.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)


def plot_degrade():
    """Junta as repetições de cada variante (sistema, chaves antigas/recentes, nº de inserções, ambiente)."""
    files = sorted((RES / "degrade").glob("*.csv"))
    if not files:
        return None
    frames = []
    for f in files:
        df = pd.read_csv(f)
        name = f.stem
        df["system"] = "delta" if "_delta_" in name else "pg"
        df["recent"] = "_recent" in name
        df["long"] = re.search(r"_u\d+", name) is not None
        last = name.split("_")[-1]
        df["tag"] = "base" if re.fullmatch(r"r\d+|u\d+|n\d+|recent", last) else last
        df["file"] = name
        frames.append(df)
    df = pd.concat(frames)
    wop = "insert"
    rows = []
    for (long_, tag), g in df.groupby(["long", "tag"]):
        fig, ax = plt.subplots(figsize=(3.4, 2.4))
        for (sysname, recent), d in g.groupby(["system", "recent"]):
            r = d[d.op == "read"].groupby("n_updates").latency_ms.median()
            ax.plot(r.index, r.values, marker=MARK[sysname], color=COLOR[sysname], markersize=3,
                    linestyle="--" if recent else "-",
                    label=f"{LABEL[sysname]}" + (", chaves recentes" if recent else ", chaves antigas"))
            w = d[d.op == wop].sort_values("n_updates").latency_ms
            rows.append({"tag": tag, "system": sysname, "read_recent": recent, "n_inserts": int(d.n_updates.max()),
                         "reps": d.file.nunique(), "read_p50_inicio_ms": r.iloc[0], "read_p50_fim_ms": r.iloc[-1],
                         "insert_p50_primeiras200_ms": w.iloc[:200].median(),
                         "insert_p50_ultimas200_ms": w.iloc[-200:].median()})
        ax.set_yscale("log")
        ax.set_xlabel("Inserções acumuladas (sem compactação)")
        ax.set_ylabel("Latência de leitura p50 (ms)")
        ax.grid(True, which="both", alpha=0.3)
        ax.legend(frameon=False, fontsize=7)
        fig.tight_layout()
        suffix = ("_longo" if long_ else "") + ("" if tag == "base" else f"_{tag}")
        for ext in ("pdf", "png"):
            fig.savefig(FIGS / f"degradacao{suffix}.{ext}", dpi=200, bbox_inches="tight")
        plt.close(fig)
    return pd.DataFrame(rows)


def env_compare(agg):
    """Mesma carga em ambientes diferentes (máquinas maiores, outra nuvem)."""
    sub = agg[(agg.rate == 0) & (agg.rows_per_file == 10_000) & (agg.rows == 100_000)]
    if sub.tag.nunique() < 2:
        return
    sub.to_csv(RES / "env_summary.csv", index=False)
    styles = {t: ls for t, ls in zip(sorted(sub.tag.unique()), itertools.cycle(["-", "--", ":", "-."]))}
    for mix in sorted(sub.mix.unique()):
        d0 = sub[sub.mix == mix]
        fig, ax = plt.subplots(figsize=(3.6, 2.6))
        for (sysname, tag), d in d0.groupby(["system", "tag"]):
            d = d.sort_values("clients")
            ax.plot(d.clients, d.throughput_ops, marker=MARK[sysname], color=COLOR[sysname],
                    linestyle=styles[tag], label=f"{LABEL[sysname]}, {envname(tag)}")
        ax.set_xscale("log", base=2); ax.set_yscale("log")
        ax.set_xticks(sorted(d0.clients.unique()))
        ax.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
        ax.set_xlabel("Clientes concorrentes"); ax.set_ylabel("Vazão (op/s)")
        ax.grid(True, which="both", alpha=0.3); ax.legend(frameon=False, fontsize=6)
        fig.tight_layout()
        for ext in ("pdf", "png"):
            fig.savefig(FIGS / f"ambientes_vazao_{mix}.{ext}", dpi=200, bbox_inches="tight")
        plt.close(fig)
    # Conflitos do Delta por ambiente
    d0 = sub[sub.system == "delta"]
    fig, ax = plt.subplots(figsize=(3.6, 2.6))
    for (mix, tag), d in d0.groupby(["mix", "tag"]):
        d = d.sort_values("clients")
        ax.plot(d.clients, 100 * d.conflict_rate, marker="o" if mix == "A" else "^",
                color=COLOR["delta"] if mix == "A" else "#6b8e23", linestyle=styles[tag],
                label=f"Mistura {mix}, {envname(tag)}")
    ax.set_xscale("log", base=2); ax.set_xticks(sorted(d0.clients.unique()))
    ax.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax.set_xlabel("Clientes concorrentes"); ax.set_ylabel("Tentativas com conflito (%)")
    ax.grid(True, alpha=0.3); ax.legend(frameon=False, fontsize=6)
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(FIGS / f"ambientes_conflitos.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)


def rpf_compare(agg):
    """Efeito do tamanho do arquivo (linhas por arquivo) no Delta."""
    sub = agg[(agg.system == "delta") & (agg.tag == "base") & (agg.rate == 0) & (agg.rows == 100_000)]
    if sub.rows_per_file.nunique() < 2:
        return
    cols = ["mix", "clients", "rows_per_file", "reps", "throughput_ops", "update_p50_ms", "update_p99_ms",
            "conflict_rate", "update_rewrite_ms", "update_commit_ms", "update_open_ms"]
    sub = sub.sort_values(["mix", "clients", "rows_per_file"])
    sub[[c for c in cols if c in sub]].to_csv(RES / "rpf_summary.csv", index=False)


def rate_summary(agg):
    sub = agg[agg.rate > 0].sort_values(["system", "rate"])
    if sub.empty:
        return
    cols = ["system", "mix", "clients", "rate", "reps", "throughput_ops", "update_p50_ms", "update_p99_ms",
            "update_service_p50_ms", "conflict_rate", "abort_rate"]
    sub[[c for c in cols if c in sub]].to_csv(RES / "rate_summary.csv", index=False)
    for p in ["p50", "p99"]:
        fig, ax = plt.subplots(figsize=(3.4, 2.4))
        for sysname, d in sub.groupby("system"):
            ax.errorbar(d.rate, d[f"update_{p}_ms"], yerr=d.get(f"update_{p}_ms_std"), label=LABEL[sysname],
                        color=COLOR[sysname], marker=MARK[sysname], capsize=3)
        ax.set_xscale("log", base=2); ax.set_yscale("log")
        ax.set_xticks(sorted(sub.rate.unique()))
        ax.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
        ax.set_xlabel("Taxa-alvo de atualizações (op/s)")
        ax.set_ylabel(f"Latência {p} (ms)")
        ax.grid(True, which="both", alpha=0.3); ax.legend(frameon=False, fontsize=8)
        fig.tight_layout()
        for ext in ("pdf", "png"):
            fig.savefig(FIGS / f"taxa_latencia_{p}.{ext}", dpi=200, bbox_inches="tight")
        plt.close(fig)


def breakdown_summary(agg):
    rows = []
    for _, r in agg[agg.system == "delta"].iterrows():
        for op in ["read", "update"]:
            parts = {b: r.get(f"{op}_{b}") for b in BREAKDOWN if pd.notna(r.get(f"{op}_{b}", np.nan))}
            if parts:
                rows.append({"mix": r.mix, "clients": r.clients, "rate": r.rate, "op": op,
                             "p50_total_ms": r.get(f"{op}_p50_ms"), **parts})
    if not rows:
        return
    df = pd.DataFrame(rows)
    df.to_csv(RES / "breakdown_summary.csv", index=False)
    d = df[df.rate == 0].sort_values(["op", "mix", "clients"])
    if d.empty:
        return
    fig, ax = plt.subplots(figsize=(3.6, 2.6))
    labels = [f"{OPNAME[o]}\n{m}, {int(c)} cl." for o, m, c in zip(d.op, d.mix, d.clients)]
    bottom = np.zeros(len(d))
    for b in BREAKDOWN:
        if b in d:
            v = d[b].fillna(0).values
            ax.bar(range(len(d)), v, bottom=bottom, label=BKNAME[b])
            bottom += v
    ax.set_xticks(range(len(d))); ax.set_xticklabels(labels, fontsize=6)
    ax.set_ylabel("Tempo médio (ms)")
    ax.legend(frameon=False, fontsize=6)
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(FIGS / f"decomposicao_delta.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)


def latex_table(agg, rows, mix):
    sub = agg[(agg.rows == rows) & (agg.mix == mix)].sort_values(["clients", "system"])
    if sub.empty:
        return ""
    ops = [o for o in ["read", "update", "insert"] if sub[f"{o}_n"].sum() > 0]
    head = " & ".join(["Sistema", "Clientes", "Vazão (op/s)"] +
                      [f"{OPNAME[o]} p50/p99 (ms)" for o in ops] + ["Conflitos"])
    lines = [r"\begin{tabular}{ll" + "r" * (2 + len(ops)) + "}", r"\toprule", head + r" \\", r"\midrule"]
    for _, r in sub.iterrows():
        cells = [LABEL[r.system], str(int(r.clients)), f"{r.throughput_ops:.1f}"]
        cells += [f"{r[f'{o}_p50_ms']:.1f} / {r[f'{o}_p99_ms']:.1f}" for o in ops]
        cells.append("--" if r.system == "pg" else f"{100 * r.conflict_rate:.1f}\\%")
        lines.append(" & ".join(cells) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines)


def main():
    FIGS.mkdir(parents=True, exist_ok=True)
    runs = load_runs()
    pr = per_run(runs)
    pr.to_csv(RES / "per_run.csv", index=False)
    agg = aggregate(pr)
    agg.to_csv(RES / "summary.csv", index=False)

    pooled_summary(pr)
    base = agg[(agg.tag == "base") & (agg.rows_per_file == 10_000)]
    rate_summary(base if not base.empty else agg[agg.rows_per_file == 10_000])
    breakdown_summary(base if not base.empty else agg[agg.rows_per_file == 10_000])
    env_compare(agg)
    rpf_compare(agg)
    tex = []
    agg_all = agg
    for tag in sorted(agg_all.tag.unique()):
        sfx = "" if tag == "base" else f"_{tag}"
        agg = agg_all[(agg_all.tag == tag) & (agg_all.rows_per_file == 10_000) & (agg_all.rate == 0)]
        for rows in sorted(agg.rows.unique()):
            for mix in sorted(agg[agg.rows == rows].mix.unique()):
                plot_metric(agg, rows, mix, "throughput_ops", "Vazão (op/s)", f"vazao_{mix}_n{rows}{sfx}")
                for op in ["read", "update", "insert"]:
                    for p in ["p50", "p99"]:
                        plot_metric(agg, rows, mix, f"{op}_{p}_ms", f"Latência {p} de {OPNAME[op]} (ms)",
                                    f"lat_{op}_{p}_{mix}_n{rows}{sfx}")
                tex.append(f"% Ambiente {tag}, mistura {mix}, {rows} linhas\n" + latex_table(agg, rows, mix))
            plot_conflicts(agg, rows, sfx)
    deg = plot_degrade()
    if deg is not None:
        deg.to_csv(RES / "degrade_summary.csv", index=False)
    # tabelas.tex não é mais gerado: ele usava a média dos percentis de cada repetição.
    # Os percentis do artigo vêm de pooled_summary.csv (amostras das repetições reunidas).

    pd.set_option("display.width", 200)
    agg = agg_all
    cols = ["tag", "system", "rows", "rows_per_file", "mix", "clients", "rate", "reps", "throughput_ops", "read_p50_ms", "read_p99_ms",
            "update_p50_ms", "update_p99_ms", "insert_p50_ms", "insert_p99_ms", "conflict_rate", "abort_rate",
            "delta_active_files", "delta_log_files"]
    print(agg[[c for c in cols if c in agg]].round(2).to_string(index=False))
    if deg is not None:
        print("\nDegradação:\n", deg.round(2).to_string(index=False))
    print(f"\nArquivos gerados em {RES}/ (pooled_summary.csv, breakdown_pooled.csv, summary.csv, per_run.csv, figs/)")


if __name__ == "__main__":
    main()

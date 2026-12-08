#!/usr/bin/env python3
"""Registra o ambiente de cada execução: versões, configuração do PostgreSQL e
latência de rede de ida e volta (RTT) até o banco e até o armazenamento de objetos.

Uso: python ambiente.py <etiqueta>   ->   results/ambiente/<etiqueta>.json
Serve para comparar ambientes: se a rede de uma nuvem for mais lenta, isso aparece aqui
e não é confundido com diferença entre Delta e PostgreSQL.
"""
import json
import os
import platform
import statistics
import sys
import time
import uuid
from pathlib import Path

import deltalake
import psycopg

from bench import storage_options  # noqa: F401  (garante o mesmo ambiente do bench.py)

N = 200
tag = sys.argv[1] if len(sys.argv) > 1 else "sem-etiqueta"
out = Path(os.environ.get("BENCH_RESULTS", "results")) / "ambiente"
out.mkdir(parents=True, exist_ok=True)


def resumo(xs):
    xs = sorted(xs)
    return {"n": len(xs), "p50_ms": statistics.median(xs), "p90_ms": xs[int(0.9 * len(xs)) - 1],
            "min_ms": xs[0], "max_ms": xs[-1]}


info = {"etiqueta": tag, "env_desc": os.environ.get("BENCH_ENV_DESC", ""),
        "quando": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "python": platform.python_version(),
        "kernel": platform.release(), "cpus": os.cpu_count(), "deltalake": deltalake.__version__}
try:
    info["cpu_modelo"] = next(l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name"))
except Exception:
    pass

# PostgreSQL: versão, configuração relevante e RTT de "SELECT 1"
with psycopg.connect(autocommit=True) as c:
    info["pg_version"] = c.execute("select version()").fetchone()[0]
    nomes = ("shared_buffers", "effective_cache_size", "work_mem", "max_connections", "synchronous_commit",
             "fsync", "full_page_writes", "wal_level", "wal_buffers", "checkpoint_timeout", "max_wal_size",
             "default_transaction_isolation", "autovacuum", "random_page_cost", "ssl")
    info["pg_settings"] = {n: (s, u) for n, s, u in c.execute(
        "select name, setting, unit from pg_settings where name = any(%s)", (list(nomes),)).fetchall()}
    rtt = []
    for _ in range(N):
        t = time.perf_counter(); c.execute("select 1").fetchone(); rtt.append((time.perf_counter() - t) * 1000)
    info["rtt_pg_select1"] = resumo(rtt[10:])

# Armazenamento de objetos: PUT e GET de um objeto de 1 KB (o tamanho de um commit pequeno do log)
corpo = os.urandom(1024)
put, get = [], []
if os.environ.get("DELTA_S3_BUCKET"):
    import boto3
    s3 = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    b = os.environ["DELTA_S3_BUCKET"]
    for i in range(N // 2):
        k = f"_rtt/{uuid.uuid4().hex}"
        t = time.perf_counter(); s3.put_object(Bucket=b, Key=k, Body=corpo); put.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter(); s3.get_object(Bucket=b, Key=k)["Body"].read(); get.append((time.perf_counter() - t) * 1000)
        s3.delete_object(Bucket=b, Key=k)
elif os.environ.get("AZURE_STORAGE_ACCOUNT_NAME"):
    from azure.storage.blob import ContainerClient
    acc = os.environ["AZURE_STORAGE_ACCOUNT_NAME"]
    cc = ContainerClient(f"https://{acc}.blob.core.windows.net", os.environ.get("DELTA_CONTAINER", "delta"),
                         credential=os.environ["AZURE_STORAGE_ACCOUNT_KEY"])
    for i in range(N // 2):
        k = f"_rtt/{uuid.uuid4().hex}"
        t = time.perf_counter(); cc.upload_blob(k, corpo); put.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter(); cc.download_blob(k).readall(); get.append((time.perf_counter() - t) * 1000)
        cc.delete_blob(k)
if put:
    info["rtt_objeto_put_1kb"] = resumo(put[5:])
    info["rtt_objeto_get_1kb"] = resumo(get[5:])

(out / f"{tag}.json").write_text(json.dumps(info, indent=2, ensure_ascii=False))
print(f"ambiente {tag}: PG SELECT 1 p50 = {info['rtt_pg_select1']['p50_ms']:.2f} ms", end="")
if put:
    print(f" | objeto PUT p50 = {info['rtt_objeto_put_1kb']['p50_ms']:.1f} ms, GET p50 = {info['rtt_objeto_get_1kb']['p50_ms']:.1f} ms")
else:
    print(" | armazenamento local (sem RTT de objeto)")

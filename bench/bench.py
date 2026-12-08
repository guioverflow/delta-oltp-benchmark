#!/usr/bin/env python3
"""Benchmark estilo YCSB: Delta Lake (delta-rs) vs PostgreSQL.

Subcomandos:
  check    --writers 8 --appends 10          verifica commits concorrentes no object storage (rode antes de tudo)
  prepare  --system pg --rows N            carrega a cópia original (pristine) no PostgreSQL
  run      --system {delta,pg} --mix {A,B,I} --clients C --rows N --rep R ...
  degrade  --system {delta,pg} --rows N --updates U --every K --reads M

Configuração por variáveis de ambiente (ver bench.env gerado pelo Terraform):
  Delta na AWS: DELTA_S3_BUCKET, AWS_REGION (credenciais pelo perfil IAM da instância)
  Delta na Azure: AZURE_STORAGE_ACCOUNT_NAME, AZURE_STORAGE_ACCOUNT_KEY, DELTA_CONTAINER
  Delta local (teste/plano B): LOCAL_DELTA_ROOT=/caminho
  PostgreSQL: PGHOST, PGUSER, PGPASSWORD, PGDATABASE, PGSSLMODE (lidas pelo psycopg)
"""
import argparse
import csv
import gzip
import json
import multiprocessing as mp
import os
import platform
import random
import string
import sys
import time
import uuid
import zlib
from pathlib import Path

import numpy as np
import pyarrow as pa

FIELDS = [f"field{i}" for i in range(10)]
FIELD_LEN = 100
ROWS_PER_FILE = 10_000          # arquivos de até 10 mil linhas (~1 MB por campo-coluna)
MAX_RETRIES = 10                # retentativas por conflito no Delta (como no LakeVilla)
MIXES = {                       # fração de (read, update, insert)
    "A": (0.50, 0.50, 0.00),
    "B": (0.95, 0.05, 0.00),
    "I": (0.00, 0.00, 1.00),
    "U": (0.00, 1.00, 0.00),    # só atualizações (experimento de taxa controlada)
}

RESULTS = Path(os.environ.get("BENCH_RESULTS", "results"))
TAG = os.environ.get("BENCH_TAG", "")   # identifica o ambiente (ex.: large, azure); vai no nome das execuções


# ---------------------------------------------------------------------------
# Dados
# ---------------------------------------------------------------------------
def key_of(i: int) -> str:
    return f"user{i:012d}"


def gen_chunk(start: int, n: int, seed: int = 42) -> pa.Table:
    """Gera n linhas determinísticas a partir de 'start' (dados aleatórios, pouco compressíveis)."""
    rng = np.random.default_rng(seed + start)
    cols = {"ycsb_key": pa.array([key_of(i) for i in range(start, start + n)], pa.string())}
    for f in FIELDS:
        raw = rng.integers(97, 123, size=(n, FIELD_LEN), dtype=np.uint8)
        cols[f] = pa.array([r.tobytes().decode("ascii") for r in raw], pa.string())
    return pa.table(cols)


def rand_value(rng: random.Random) -> str:
    return "".join(rng.choices(string.ascii_lowercase, k=FIELD_LEN))


class ScrambledZipfian:
    """Gerador Zipfian 'embaralhado' do YCSB (theta=0.99, hash FNV-64)."""

    def __init__(self, n: int, rng: random.Random, theta: float = 0.99):
        self.n, self.rng, self.theta = n, rng, theta
        i = np.arange(1, n + 1, dtype=np.float64)
        self.zetan = float(np.sum(1.0 / i ** theta))
        zeta2 = 1.0 + 0.5 ** theta
        self.alpha = 1.0 / (1.0 - theta)
        self.eta = (1 - (2.0 / n) ** (1 - theta)) / (1 - zeta2 / self.zetan)

    def _zipf(self) -> int:
        u = self.rng.random()
        uz = u * self.zetan
        if uz < 1.0:
            return 0
        if uz < 1.0 + 0.5 ** self.theta:
            return 1
        return int(self.n * (self.eta * u - self.eta + 1) ** self.alpha) % self.n

    @staticmethod
    def _fnv64(v: int) -> int:
        h = 0xCBF29CE484222325
        for _ in range(8):
            h ^= v & 0xFF
            h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
            v >>= 8
        return h

    def next(self) -> int:
        return self._fnv64(self._zipf()) % self.n


# ---------------------------------------------------------------------------
# Backends
# ---------------------------------------------------------------------------
class DeltaBackend:
    name = "delta"

    def __init__(self, table_path: str):
        from deltalake import DeltaTable, QueryBuilder, write_deltalake
        from deltalake.exceptions import CommitFailedError
        self.DeltaTable, self.QueryBuilder, self.write = DeltaTable, QueryBuilder, write_deltalake
        self.Conflict = CommitFailedError
        self.uri, self.so = delta_uri(table_path), storage_options()

    def table(self):
        # Uma aplicação precisa enxergar a versão mais recente: abre a tabela a cada operação.
        return self.DeltaTable(self.uri, storage_options=self.so)

    # Cada operação devolve um dicionário com a decomposição do tempo (ms):
    #   open_ms    abrir a versão mais recente da tabela (ler o log/checkpoint)
    #   scan_ms    localizar os arquivos que contêm a chave (métrica do delta-rs)
    #   rewrite_ms ler, alterar e regravar o arquivo (execution_time - scan_time do delta-rs)
    #   commit_ms  confirmar no log (tempo da chamada menos a execução reportada pelo delta-rs)
    #   query_ms   executar a consulta de leitura
    def read(self, key):
        t0 = time.perf_counter(); dt = self.table(); t1 = time.perf_counter()
        qb = self.QueryBuilder().register("t", dt)
        qb.execute(f"SELECT * FROM t WHERE ycsb_key = '{key}'").read_all()
        t2 = time.perf_counter()
        return {"open_ms": (t1 - t0) * 1000, "query_ms": (t2 - t1) * 1000}

    def update(self, key, value):
        t0 = time.perf_counter(); dt = self.table(); t1 = time.perf_counter()
        m = dt.update(updates={"field0": f"'{value}'"}, predicate=f"ycsb_key = '{key}'")
        t2 = time.perf_counter()
        call_ms = (t2 - t1) * 1000
        exec_ms, scan_ms = float(m.get("execution_time_ms", 0)), float(m.get("scan_time_ms", 0))
        return {"open_ms": (t1 - t0) * 1000, "scan_ms": scan_ms, "rewrite_ms": max(exec_ms - scan_ms, 0.0),
                "commit_ms": max(call_ms - exec_ms, 0.0)}

    def insert(self, key, value):
        row = pa.table({"ycsb_key": [key], **{f: [value] for f in FIELDS}})
        self.write(self.uri, row, mode="append", storage_options=self.so)
        return {}

    def close(self):
        pass


class PgBackend:
    name = "pg"

    def __init__(self, table: str = "usertable"):
        import psycopg
        self.conn = psycopg.connect(autocommit=True)   # cada operação = 1 transação (Read Committed)
        self.t = table
        self.Conflict = psycopg.errors.SerializationFailure

    def read(self, key):
        self.conn.execute(f"SELECT * FROM {self.t} WHERE ycsb_key = %s", (key,)).fetchall()
        return {}

    def update(self, key, value):
        self.conn.execute(f"UPDATE {self.t} SET field0 = %s WHERE ycsb_key = %s", (value, key))
        return {}

    def insert(self, key, value):
        self.conn.execute(f"INSERT INTO {self.t} VALUES (%s{', %s' * len(FIELDS)})", (key, *([value] * len(FIELDS))))
        return {}

    def close(self):
        self.conn.close()


def delta_uri(path: str) -> str:
    local = os.environ.get("LOCAL_DELTA_ROOT")
    if local:
        return str(Path(local) / path)
    if os.environ.get("DELTA_S3_BUCKET"):
        return f"s3://{os.environ['DELTA_S3_BUCKET']}/{path}"
    acc, cont = os.environ["AZURE_STORAGE_ACCOUNT_NAME"], os.environ.get("DELTA_CONTAINER", "delta")
    return f"abfss://{cont}@{acc}.dfs.core.windows.net/{path}"


def storage_options():
    if os.environ.get("LOCAL_DELTA_ROOT"):
        return None
    if os.environ.get("DELTA_S3_BUCKET"):
        # Credenciais vêm do perfil IAM da instância. Commits concorrentes usam a escrita
        # condicional do S3 (If-None-Match); o delta-rs 1.x não usa mais DynamoDB.
        so = {"AWS_REGION": os.environ.get("AWS_REGION", "us-east-1"), "conditional_put": "etag"}
    else:
        so = {"account_name": os.environ["AZURE_STORAGE_ACCOUNT_NAME"],
              "account_key": os.environ["AZURE_STORAGE_ACCOUNT_KEY"]}
    so.update(json.loads(os.environ.get("DELTA_STORAGE_OPTIONS", "{}")))   # ajustes sem mudar o código
    return so


def _list_objects(path: str):
    """Lista (nome, tamanho) de todos os objetos sob o caminho da tabela."""
    prefix = path.rstrip("/") + "/"
    if os.environ.get("LOCAL_DELTA_ROOT"):
        root = Path(delta_uri(path))
        for p in root.rglob("*"):
            if p.is_file():
                yield str(p.relative_to(root.parent.parent)), p.stat().st_size
    elif os.environ.get("DELTA_S3_BUCKET"):
        import boto3
        s3 = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "us-east-1"))
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=os.environ["DELTA_S3_BUCKET"], Prefix=prefix):
            for o in page.get("Contents", []):
                yield o["Key"], o["Size"]
    else:
        from azure.storage.blob import ContainerClient
        acc = os.environ["AZURE_STORAGE_ACCOUNT_NAME"]
        cc = ContainerClient(f"https://{acc}.blob.core.windows.net", os.environ.get("DELTA_CONTAINER", "delta"),
                             credential=os.environ["AZURE_STORAGE_ACCOUNT_KEY"])
        for b in cc.list_blobs(name_starts_with=prefix):
            if b.size is not None and not b.name.endswith("/"):
                yield b.name, b.size


def delta_storage_stats(path: str) -> dict:
    """Conta arquivos de dados ativos, versões e tamanho do _delta_log."""
    from deltalake import DeltaTable
    dt = DeltaTable(delta_uri(path), storage_options=storage_options())
    stats = {"delta_version": dt.version(), "delta_active_files": len(dt.file_uris())}
    log_files, log_bytes, data_files, data_bytes = 0, 0, 0, 0
    for name, size in _list_objects(path):
        if "_delta_log/" in name:
            log_files += 1; log_bytes += size
        else:
            data_files += 1; data_bytes += size
    stats.update(delta_log_files=log_files, delta_log_bytes=log_bytes,
                 delta_data_files_total=data_files, delta_data_bytes_total=data_bytes)
    return stats


# ---------------------------------------------------------------------------
# Preparação das tabelas
# ---------------------------------------------------------------------------
def prepare_pg_pristine(rows: int):
    import psycopg
    t = f"usertable_pristine_{rows}"
    with psycopg.connect(autocommit=True) as c:
        exists = c.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0]
        if exists and c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == rows:
            print(f"[pg] {t} já existe"); return
        c.execute(f"DROP TABLE IF EXISTS {t}")
        cols = ", ".join(f"{f} TEXT" for f in FIELDS)
        c.execute(f"CREATE TABLE {t} (ycsb_key TEXT PRIMARY KEY, {cols})")
        t0 = time.time()
        with c.cursor() as cur, cur.copy(f"COPY {t} FROM STDIN") as cp:
            for s in range(0, rows, ROWS_PER_FILE):
                chunk = gen_chunk(s, min(ROWS_PER_FILE, rows - s)).to_pylist()
                for r in chunk:
                    cp.write_row([r["ycsb_key"], *[r[f] for f in FIELDS]])
        c.execute(f"VACUUM ANALYZE {t}")
        print(f"[pg] {t} carregada em {time.time() - t0:.1f}s")


def reset_pg(rows: int):
    import psycopg
    with psycopg.connect(autocommit=True) as c:
        c.execute("DROP TABLE IF EXISTS usertable")
        c.execute(f"CREATE TABLE usertable AS TABLE usertable_pristine_{rows}")
        c.execute("ALTER TABLE usertable ADD PRIMARY KEY (ycsb_key)")
        c.execute("VACUUM ANALYZE usertable")


def reset_delta(rows: int, path: str, rpf: int = ROWS_PER_FILE):
    """Cria uma tabela nova em 'path', em arquivos de até 'rpf' linhas, e gera um checkpoint."""
    from deltalake import DeltaTable, write_deltalake
    uri, so = delta_uri(path), storage_options()
    for s in range(0, rows, rpf):
        write_deltalake(uri, gen_chunk(s, min(rpf, rows - s)), mode="append", storage_options=so)
    DeltaTable(uri, storage_options=so).create_checkpoint()


# ---------------------------------------------------------------------------
# Execução de uma rodada
# ---------------------------------------------------------------------------
def make_backend(system: str, delta_path: str):
    return DeltaBackend(delta_path) if system == "delta" else PgBackend()


BREAKDOWN = ["open_ms", "query_ms", "scan_ms", "rewrite_ms", "commit_ms"]


def do_op(be, op, key, value):
    """Executa uma operação com retentativas em caso de conflito.
    Retorna (ok, tentativas, conflitos, erro, decomposição da tentativa bem-sucedida)."""
    attempts = conflicts = 0
    while True:
        attempts += 1
        try:
            parts = (getattr(be, op)(key, value) if op != "read" else be.read(key)) or {}
            return True, attempts, conflicts, "", parts
        except be.Conflict:
            conflicts += 1
            if conflicts > MAX_RETRIES:
                return False, attempts, conflicts, "max_retries", {}
        except Exception as e:  # noqa: BLE001 - registra qualquer outra falha
            return False, attempts, conflicts, f"{type(e).__name__}: {str(e)[:120]}", {}


def worker(cid, args, delta_path, t_start, t_end, out_q):
    rng = random.Random(zlib.crc32(f"{args.system}-{args.mix}-{args.rep}-{cid}".encode()))
    zipf = ScrambledZipfian(args.rows, rng)
    p_read, p_upd, _ = MIXES[args.mix]
    be = make_backend(args.system, delta_path)
    next_insert = 10**9 + cid * 10**7          # chaves novas, sem colisão entre clientes
    rows = []
    # Taxa controlada: cada cliente recebe chegadas de Poisson com taxa rate/clients (malha aberta).
    # A latência é medida a partir do instante agendado, incluindo a espera na fila quando o sistema
    # não acompanha a taxa (evita a "omissão coordenada"); service_ms é só o tempo de execução.
    rate_c = args.rate / args.clients if args.rate > 0 else 0.0
    sched = t_start + (rng.expovariate(rate_c) if rate_c else 0.0)
    while time.time() < t_start:
        time.sleep(0.001)
    while True:
        if rate_c:
            if sched >= t_end:
                break
            delay = sched - time.time()
            if delay > 0:
                time.sleep(delay)
            t_ref = sched
            sched += rng.expovariate(rate_c)
        else:
            t_ref = time.time()
            if t_ref >= t_end:
                break
        u = rng.random()
        if u < p_read:
            op, key = "read", key_of(zipf.next())
        elif u < p_read + p_upd:
            op, key = "update", key_of(zipf.next())
        else:
            op, key = "insert", key_of(next_insert); next_insert += 1
        t_exec = time.time()
        ok, att, conf, err, parts = do_op(be, op, key, rand_value(rng))
        t_done = time.time()
        rows.append((cid, round(t_ref - t_start, 4), op, round((t_done - t_ref) * 1000, 3), int(ok), att, conf, err,
                     round((t_done - t_exec) * 1000, 3), *[round(parts[b], 3) if b in parts else "" for b in BREAKDOWN]))
    be.close()
    out_q.put(rows)


def run(args):
    rate_tag = f"_q{args.rate:g}" if args.rate > 0 else ""
    rpf_tag = f"_f{args.rows_per_file}" if args.rows_per_file != ROWS_PER_FILE else ""
    env_tag = f"_{TAG}" if TAG else ""
    run_id = f"{args.system}_{args.mix}_c{args.clients}_n{args.rows}{rate_tag}{rpf_tag}_r{args.rep}{env_tag}"
    raw = RESULTS / "raw" / f"{run_id}.csv.gz"
    if raw.exists() and not args.force:
        print(f"[skip] {run_id} já executado"); return
    raw.parent.mkdir(parents=True, exist_ok=True)

    delta_path = f"runs/{run_id}_{uuid.uuid4().hex[:6]}"
    t0 = time.time()
    if args.system == "delta":
        reset_delta(args.rows, delta_path, args.rows_per_file)
    else:
        prepare_pg_pristine(args.rows)
        reset_pg(args.rows)
    print(f"[{run_id}] tabela pronta em {time.time() - t0:.1f}s; executando {args.clients} clientes")

    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    t_start = time.time() + 5
    t_end = t_start + args.warmup + args.duration
    procs = [ctx.Process(target=worker, args=(c, args, delta_path, t_start, t_end, q)) for c in range(args.clients)]
    for p in procs:
        p.start()
    allrows = []
    for _ in procs:
        allrows.extend(q.get())
    for p in procs:
        p.join()

    with gzip.open(raw, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["client", "t", "op", "latency_ms", "ok", "attempts", "conflicts", "error", "service_ms", *BREAKDOWN])
        w.writerows(allrows)

    meta = {"run_id": run_id, "system": args.system, "mix": args.mix, "clients": args.clients,
            "rows": args.rows, "rep": args.rep, "warmup_s": args.warmup, "duration_s": args.duration,
            "rate": args.rate, "rows_per_file": args.rows_per_file, "tag": TAG,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t_start)),
            "n_ops": len(allrows), "env": os.environ.get("BENCH_ENV_DESC", platform.node()),
            "delta_path": delta_path if args.system == "delta" else ""}
    if args.system == "delta":
        meta.update(delta_storage_stats(delta_path))
    append_meta(RESULTS / "runs.jsonl", meta)
    ok = sum(r[4] for r in allrows)
    print(f"[{run_id}] {len(allrows)} operações ({ok} ok) -> {raw}")


def append_meta(path: Path, meta: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(meta) + "\n")


# ---------------------------------------------------------------------------
# Degradação da leitura com o acúmulo de arquivos
# ---------------------------------------------------------------------------
def degrade(args):
    run_id = (f"degrade_{args.system}_{args.op}_n{args.rows}" + ("_recent" if args.read_recent else "")
              + (f"_u{args.updates}" if args.updates != 2000 else "") + (f"_r{args.rep}" if args.rep > 1 else "")
              + (f"_{TAG}" if TAG else ""))
    out = RESULTS / "degrade" / f"{run_id}.csv"
    if out.exists() and not args.force:
        print(f"[skip] {run_id} já executado"); return
    out.parent.mkdir(parents=True, exist_ok=True)
    delta_path = f"runs/{run_id}_{uuid.uuid4().hex[:6]}"
    if args.system == "delta":
        reset_delta(args.rows, delta_path)
    else:
        prepare_pg_pristine(args.rows); reset_pg(args.rows)
    be = make_backend(args.system, delta_path)
    rng = random.Random(7 + 1000 * args.rep)
    rows = []

    inserted = []

    def measure(n_updates):
        for _ in range(args.reads):
            # --read-recent: lê chaves recém-inseridas (espalhadas nos arquivos pequenos), se houver
            k = rng.choice(inserted[-args.every:]) if (args.read_recent and inserted) else key_of(rng.randrange(args.rows))
            t0 = time.perf_counter(); be.read(k)
            rows.append((n_updates, "read", round((time.perf_counter() - t0) * 1000, 3)))

    measure(0)
    for i in range(1, args.updates + 1):
        # 'insert' acumula arquivos pequenos (cada append cria um arquivo); no copy-on-write do
        # delta-rs, 'update' substitui o arquivo e não aumenta o número de arquivos ativos.
        k = key_of(10**9 + i) if args.op == "insert" else key_of(rng.randrange(args.rows))
        t0 = time.perf_counter(); do_op(be, args.op, k, rand_value(rng))
        inserted.append(k) if args.op == "insert" else None
        rows.append((i, args.op, round((time.perf_counter() - t0) * 1000, 3)))
        if i % args.every == 0:
            measure(i)
            print(f"[{run_id}] {i}/{args.updates} operações")
    be.close()
    with open(out, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["n_updates", "op", "latency_ms"]); w.writerows(rows)
    meta = {"run_id": run_id, "system": args.system, "op": args.op, "rows": args.rows, "updates": args.updates,
            "read_recent": args.read_recent, "rep": args.rep, "tag": TAG,
            "env": os.environ.get("BENCH_ENV_DESC", platform.node())}
    if args.system == "delta":
        meta.update(delta_storage_stats(delta_path))
    append_meta(RESULTS / "degrade.jsonl", meta)
    print(f"[{run_id}] concluído -> {out}")



# ---------------------------------------------------------------------------
# Verificação de segurança: commits concorrentes não podem perder escritas
# ---------------------------------------------------------------------------
def _append_worker(path, wid, n, q):
    from deltalake import write_deltalake
    from deltalake.exceptions import CommitFailedError
    ok = err = 0
    for i in range(n):
        row = pa.table({"ycsb_key": [f"check-{wid}-{i}"], **{f: ["x"] for f in FIELDS}})
        for _ in range(MAX_RETRIES + 1):
            try:
                write_deltalake(delta_uri(path), row, mode="append", storage_options=storage_options())
                ok += 1; break
            except CommitFailedError:
                continue
            except Exception as e:  # noqa: BLE001
                err += 1; q.put(("erro", f"{type(e).__name__}: {str(e)[:300]}")); break
    q.put(("ok", ok))


def check_concurrency(args):
    from deltalake import DeltaTable
    path = f"checks/concurrency_{uuid.uuid4().hex[:6]}"
    reset_delta(ROWS_PER_FILE, path)
    ctx = mp.get_context("spawn"); q = ctx.Queue()
    procs = [ctx.Process(target=_append_worker, args=(path, w, args.appends, q)) for w in range(args.writers)]
    for p in procs: p.start()
    for p in procs: p.join()
    oks, erros = 0, []
    while not q.empty():
        kind, v = q.get()
        if kind == "ok": oks += v
        else: erros.append(v)
    dt = DeltaTable(delta_uri(path), storage_options=storage_options())
    n_check = dt.count() - ROWS_PER_FILE
    esperado = args.writers * args.appends
    print(f"escritas confirmadas: {oks}/{esperado}; linhas na tabela: {n_check}; versão: {dt.version()}")
    for e in erros[:3]:
        print("  erro:", e)
    if erros or oks != esperado or n_check != esperado:
        print("FALHOU: não rode a matriz; me mande esta saída."); return 1
    print("OK: commits concorrentes funcionando sem perda de escritas."); return 0


# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prepare"); p.add_argument("--rows", type=int, required=True)

    r = sub.add_parser("run")
    r.add_argument("--system", choices=["delta", "pg"], required=True)
    r.add_argument("--mix", choices=list(MIXES), required=True)
    r.add_argument("--clients", type=int, required=True)
    r.add_argument("--rows", type=int, default=100_000)
    r.add_argument("--rep", type=int, default=1)
    r.add_argument("--duration", type=int, default=120)
    r.add_argument("--warmup", type=int, default=20)
    r.add_argument("--rate", type=float, default=0.0,
                   help="taxa-alvo total (op/s) em malha aberta; 0 = cada cliente executa o mais rápido possível")
    r.add_argument("--rows-per-file", type=int, default=ROWS_PER_FILE,
                   help="linhas por arquivo na carga inicial do Delta (padrão 10 mil, ~10 MB)")
    r.add_argument("--force", action="store_true")

    d = sub.add_parser("degrade")
    d.add_argument("--system", choices=["delta", "pg"], required=True)
    d.add_argument("--rows", type=int, default=100_000)
    d.add_argument("--op", choices=["insert", "update"], default="insert")
    d.add_argument("--updates", type=int, default=2000, help="número de operações de escrita acumuladas")
    d.add_argument("--every", type=int, default=100)
    d.add_argument("--reads", type=int, default=20)
    d.add_argument("--read-recent", action="store_true", help="lê chaves recém-inseridas em vez de chaves antigas")
    d.add_argument("--rep", type=int, default=1)
    d.add_argument("--force", action="store_true")

    k = sub.add_parser("check")
    k.add_argument("--writers", type=int, default=8)
    k.add_argument("--appends", type=int, default=10)

    args = ap.parse_args(argv)
    if args.cmd == "check":
        return check_concurrency(args)
    if args.cmd == "prepare":
        prepare_pg_pristine(args.rows)
    elif args.cmd == "run":
        run(args)
    else:
        degrade(args)


if __name__ == "__main__":
    sys.exit(main())

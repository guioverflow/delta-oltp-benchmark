"""Une os resultados da AWS e da Azure em uma pasta só, para a análise conjunta.
Uso (na raiz do repositório):  python ferramentas/unir_resultados.py
Saída: resultados/unificado/ (pode ser apagada e recriada a qualquer momento)."""
import shutil
from pathlib import Path

raiz = Path(__file__).resolve().parent.parent / "resultados"
destino = raiz / "unificado"
shutil.rmtree(destino, ignore_errors=True)
for sub in ("raw", "degrade", "ambiente"):
    (destino / sub).mkdir(parents=True, exist_ok=True)
# results_v1 não entra: suas 36 execuções já estão em results_aws.
for nuvem in ("results_aws", "results_azure"):
    origem = raiz / nuvem
    for sub in ("raw", "degrade", "ambiente"):
        for f in (origem / sub).glob("*"):
            shutil.copy2(f, destino / sub / f.name)
    for jl in ("runs.jsonl", "degrade.jsonl"):
        with open(destino / jl, "a", encoding="utf-8") as out:
            out.write((origem / jl).read_text(encoding="utf-8"))
print(f"resultados unidos em {destino}")

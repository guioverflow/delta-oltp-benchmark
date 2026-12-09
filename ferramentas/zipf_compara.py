"""Compara o Zipfian embaralhado do kit com o do YCSB original:
probabilidade da chave mais popular e probabilidade de duas atualizações
caírem no mesmo arquivo (soma de p_arquivo^2), por amostragem."""
import random, sys
import numpy as np
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent / "bench"))
from bench import ScrambledZipfian  # noqa: E402

N, AMOSTRAS = 100_000, 400_000
FNV_OFF, FNV_PRIME = 0xCBF29CE484222325, 1099511628211
def fnv64(v):
    h = FNV_OFF
    for _ in range(8):
        h ^= v & 0xFF; h = (h * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF; v >>= 8
    return h

class ZipfYCSB:  # ZipfianGenerator do YCSB sobre ITEM_COUNT = 1e10, com ZETAN pré-calculado
    def __init__(self, n, rng, theta=0.99, items=10_000_000_000, zetan=26.46902820178302):
        self.n, self.rng, self.theta, self.items, self.zetan = n, rng, theta, items, zetan
        zeta2 = 1 + 0.5 ** theta
        self.alpha = 1 / (1 - theta)
        self.eta = (1 - (2 / items) ** (1 - theta)) / (1 - zeta2 / zetan)
    def next(self):
        u = self.rng.random(); uz = u * self.zetan
        if uz < 1: r = 0
        elif uz < 1 + 0.5 ** self.theta: r = 1
        else: r = int(self.items * (self.eta * u - self.eta + 1) ** self.alpha)
        return fnv64(r) % self.n

for nome, g in [("kit", ScrambledZipfian(N, random.Random(1))), ("YCSB", ZipfYCSB(N, random.Random(1)))]:
    ks = np.array([g.next() for _ in range(AMOSTRAS)])
    top = np.bincount(ks, minlength=N).max() / AMOSTRAS
    res = []
    for linhas in (1_000, 10_000, 100_000):
        p = np.bincount(ks // linhas) / AMOSTRAS
        res.append(f"{N//linhas} arq.: {np.sum(p**2):.3f}")
    print(f"{nome:5s} chave mais popular: {100*top:.1f}% | P(mesmo arquivo): " + " | ".join(res))
print("referência uniforme: 100 arq. 0.010 | 10 arq. 0.100 | 1 arq. 1.000")

# Tabela de 1 milhão de linhas (100 arquivos de 10 mil linhas): o gerador do kit sorteia sobre 1 milhão de chaves.
N1M = 1_000_000
g = ScrambledZipfian(N1M, random.Random(1))
ks = np.array([g.next() for _ in range(AMOSTRAS)])
p = np.bincount(ks // 10_000) / AMOSTRAS
print(f"kit 1M chave mais popular: {100 * np.bincount(ks, minlength=N1M).max() / AMOSTRAS:.1f}% | "
      f"P(mesmo arquivo), 100 arq.: {np.sum(p**2):.3f}")

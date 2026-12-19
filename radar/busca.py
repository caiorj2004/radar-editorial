"""
Busca no histórico de notícias, para o agente. Três métodos:

- "palavras": BM25, bom para nomes próprios e siglas;
- "significado": embeddings multilíngues, bom para paráfrases e para achar notícia em inglês com pergunta em português;
- "hibrida": junta as duas listas por Reciprocal Rank Fusion.

Precisa de numpy e fastembed (agente/requirements.txt), só para o método por significado.
"""

import math
import re
import unicodedata
from collections import Counter

# Comparado em 17/12/2026 com paraphrase-multilingual-MiniLM-L12-v2: mesmo acerto (29 de 32 entre as 5 primeiras),
# mas indexa 500 notícias em menos de 1 segundo, contra 63. Num servidor gratuito, isso decide.
MODELO = "minishlab/potion-multilingual-128M"
K1, B = 1.2, 0.75
RRF = 60
MESMO_ASSUNTO = 0.65  # proximidade a partir da qual duas notícias contam como do mesmo assunto
COBERTURA_MINIMA = 0.5  # parte da pergunta, pesada pela raridade dos termos, que a notícia precisa conter

VAZIAS = set("""a ao aos as à às com como da das de do dos e é em entre essa esse esta este eu foi há isso ja já la mais mas me
na nas no nos o os ou para pela pelas pelo pelos por porque qual quais quando quanto quantos que quem se sem ser seu sua são
sobre também tem teve um uma the of to in on for and is are with at by from an it its this that
algum alguma vai""".split())


def _sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()


def termos(texto: str) -> list[str]:
    """Minúsculas, sem palavras vazias, sem acento e sem plural simples."""
    # As vazias saem antes do acento: senão "Pará" viraria "para" e seria descartado.
    palavras = [_sem_acento(p) for p in re.findall(r"\w+", texto.lower()) if p not in VAZIAS]
    return [p[:-1] if len(p) > 4 and p.endswith("s") else p for p in palavras if p]


def texto_da_noticia(n: dict) -> str:
    """Título, trecho da fonte e resumo da IA. O resumo em português ajuda a achar as notícias em inglês."""
    trecho = "" if n["source"] == "Hacker News" else n["summary"]
    return ". ".join(p for p in (n["title"], (n.get("llm") or {}).get("summary", ""), trecho) if p)


class Busca:
    def __init__(self, noticias: list[dict], vetorizar=None):
        """vetorizar: função [textos] -> matriz. Sem ela, só o método por palavras funciona."""
        self.noticias = noticias
        textos = [texto_da_noticia(n) for n in noticias]
        self.contagens = [Counter(termos(t)) for t in textos]
        self.tamanhos = [sum(c.values()) for c in self.contagens]
        self.media = sum(self.tamanhos) / max(1, len(textos))
        self.em_quantas = Counter(t for c in self.contagens for t in c)
        self.vetorizar = vetorizar
        self.vetores = self._normalizar(vetorizar(textos)) if vetorizar else None

    @staticmethod
    def _normalizar(matriz):
        import numpy as np
        m = np.asarray(list(matriz), dtype="float32")
        return m / np.linalg.norm(m, axis=1, keepdims=True).clip(1e-9)

    def _palavras(self, pergunta: str, minima: float = 0.0) -> list[int]:
        pontos, cobertura, total = Counter(), Counter(), 0.0
        for t in set(termos(pergunta)):
            n = self.em_quantas.get(t, 0)
            idf = math.log(1 + (len(self.noticias) - n + 0.5) / (n + 0.5))
            total += idf
            for i, c in enumerate(self.contagens):
                if t in c:
                    cobertura[i] += idf
                    pontos[i] += idf * c[t] * (K1 + 1) / (c[t] + K1 * (1 - B + B * self.tamanhos[i] / self.media))
        return [i for i, _ in pontos.most_common() if cobertura[i] >= minima * total]

    def _significado(self, pergunta: str) -> list[int]:
        proximidade = self.vetores @ self._normalizar(self.vetorizar([pergunta]))[0]
        return [int(i) for i in (-proximidade).argsort()]

    def repercussao(self, filtro, quantas: int = 10) -> list[dict]:
        """
        As notícias de maior repercussão: as que têm mais notícias parecidas no período. Uma por assunto, a mais central.
        Serve para "últimas notícias do Brasil", em que não há palavra para procurar.
        """
        indices = sorted((i for i, n in enumerate(self.noticias) if filtro(n)), key=lambda i: self.noticias[i]["publishedAt"], reverse=True)
        if self.vetores is None or not indices:
            return [self.noticias[i] for i in indices[:quantas]]
        proximidade = self.vetores[indices] @ self.vetores[indices].T
        parecidas = proximidade > MESMO_ASSUNTO
        saida, usadas = [], set()
        for k in sorted(range(len(indices)), key=lambda k: (-int(parecidas[k].sum()),
                                                                    -float((proximidade[k] * parecidas[k]).sum()))):
            if k in usadas:
                continue
            usadas |= {int(j) for j in parecidas[k].nonzero()[0]}
            saida.append(self.noticias[indices[k]])
        return saida[:quantas]

    def buscar(self, pergunta: str, quantas: int = 5, metodo: str = "hibrida", filtro=None) -> list[dict]:
        listas = []
        if metodo in ("palavras", "hibrida"):
            # Na combinação, as palavras só opinam quando cobrem boa parte da pergunta. Sem isso, termos genéricos
            # traziam notícias sem relação e a combinação ficava pior que o método por significado sozinho.
            listas.append(self._palavras(pergunta, COBERTURA_MINIMA if metodo == "hibrida" else 0.0))
        if metodo in ("significado", "hibrida"):
            listas.append(self._significado(pergunta))
        pontos = Counter()
        for lista in listas:
            if filtro:
                lista = [i for i in lista if filtro(self.noticias[i])]
            for posicao, i in enumerate(lista[:50]):
                pontos[i] += 1 / (RRF + posicao + 1)
        return [self.noticias[i] for i, _ in pontos.most_common(quantas)]


def carregar_modelo(nome: str = MODELO):
    """Função que transforma textos em vetores. Baixa o modelo na primeira vez (cerca de 500 MB)."""
    from fastembed import TextEmbedding
    modelo = TextEmbedding(nome)
    return lambda textos: list(modelo.embed(textos, batch_size=32))

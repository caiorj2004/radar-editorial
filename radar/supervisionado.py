"""
Segunda abordagem: TF-IDF + regressão logística. Precisa de scikit-learn (avaliacao/requirements.txt).

Treina com duas origens, nunca com a parte de teste da amostra:
1. notícias fora da amostra cujo tema veio da própria fonte (ex.: editoria). É um rótulo fraco: gratuito, mas imperfeito;
2. os rótulos manuais da parte de ajuste, com peso maior.

Também saem do treino as notícias com título quase igual ao de uma notícia da amostra (o mesmo fato em outra fonte).
"""

import re
from collections import Counter

from .historico import _palavras, mesma_noticia

VERSAO = "tfidf-logistica-v1"
PESO_MANUAL = 3


def texto(n: dict) -> str:
    """Título duas vezes, para pesar mais. Tira assinaturas que denunciariam a fonte, e não o assunto."""
    resumo = re.sub(r"\bRead (more|the full article on \S+)\b.*$", "", n["summary"])
    if resumo.startswith("Em discussão no Hacker News"):
        resumo = ""
    return f"{n['title']} {n['title']} {resumo}"


def montar_treino(base: dict, amostra: list[dict], rotulos: dict) -> tuple[list[str], list[str], list[float]]:
    ids = {n["id"] for n in amostra}
    titulos = [_palavras(n["title"]) for n in amostra]
    textos, temas, pesos = [], [], []
    for n in base.values():
        if n["id"] in ids or n["classifiedBy"]["theme"] != "fonte":
            continue
        palavras = _palavras(n["title"])
        if any(mesma_noticia(palavras, t) for t in titulos):
            continue
        textos.append(texto(n)), temas.append(n["theme"]), pesos.append(1)
    for n in amostra:
        rotulo = rotulos.get(n["id"], {})
        if n["split"] == "ajuste" and rotulo.get("theme"):
            textos.append(texto(n)), temas.append(rotulo["theme"]), pesos.append(PESO_MANUAL)
    return textos, temas, pesos


def treinar(textos: list[str], temas: list[str], pesos: list[float]):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    modelo = make_pipeline(
        TfidfVectorizer(strip_accents="unicode", ngram_range=(1, 2), sublinear_tf=True),
        LogisticRegression(C=10, class_weight="balanced", max_iter=2000, random_state=42),
    )
    return modelo.fit(textos, temas, logisticregression__sample_weight=pesos)


def cobertura(temas: list[str]) -> dict:
    return dict(Counter(temas).most_common())

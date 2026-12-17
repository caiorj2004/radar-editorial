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


def prever(noticias: list[dict], base: dict, amostra: list[dict], rotulos: dict, dobras: int = 10) -> list[str]:
    """
    Prevê sem que o modelo veja o rótulo da própria notícia. Na parte de ajuste, que também serve de treino,
    usa validação cruzada: cada dobra é prevista por um modelo treinado sem os rótulos dela.
    """
    de_ajuste = {n["id"] for n in amostra if n["split"] == "ajuste"}
    if not any(n["id"] in de_ajuste for n in noticias):
        modelo = treinar(*montar_treino(base, amostra, rotulos))
        return [str(t) for t in modelo.predict([texto(n) for n in noticias])]
    previstos = [""] * len(noticias)
    for d in range(dobras):
        indices = range(d, len(noticias), dobras)
        fora = {noticias[i]["id"] for i in indices}
        if not fora:
            continue
        modelo = treinar(*montar_treino(base, amostra, {k: v for k, v in rotulos.items() if k not in fora}))
        for i, tema in zip(indices, modelo.predict([texto(noticias[i]) for i in indices])):
            previstos[i] = str(tema)
    return previstos


def cobertura(temas: list[str]) -> dict:
    return dict(Counter(temas).most_common())

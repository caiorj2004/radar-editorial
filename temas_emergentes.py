"""
Procura assuntos que a lista fixa de temas não cobre bem. Uso: python temas_emergentes.py [--dias 14]

Agrupa as notícias recentes pelo significado (os mesmos vetores da busca do agente) com HDBSCAN e aponta
os grupos que a taxonomia espalha por vários temas ou joga em Sociedade, o tema de quando nada se encaixa.
É uma lista de candidatos para revisão humana: nenhum tema novo entra sem a aprovação do Caio.
Como na ANTT, só que com vetores de significado em vez de TF-IDF, e sem precisar escolher o número de grupos.

Grava avaliacao/temas_emergentes.md.
"""

import argparse
import math
from collections import Counter
from datetime import datetime, timedelta

import numpy as np
from sklearn.cluster import HDBSCAN

from radar import busca, coleta, historico, taxonomia

RELATORIO = coleta.RAIZ / "avaliacao" / "temas_emergentes.md"
MINIMO_DO_GRUPO = 5
ESPALHADO = 0.6  # se o tema mais comum do grupo tem menos que isso, a taxonomia não sabe onde pôr o assunto


def tema(n: dict) -> str:
    return (n.get("llm") or {}).get("theme") or n["theme"]


def termos_do_grupo(grupo: list[dict], todos: list[dict], quantos: int = 6) -> list[str]:
    """Palavras que mais distinguem o grupo do resto (c-TF-IDF)."""
    no_grupo = Counter(t for n in grupo for t in set(busca.termos(busca.texto_da_noticia(n))))
    no_total = Counter(t for n in todos for t in set(busca.termos(busca.texto_da_noticia(n))))
    peso = {t: (c / len(grupo)) * math.log(len(todos) / no_total[t]) for t, c in no_grupo.items() if c >= 2}
    return [t for t, _ in sorted(peso.items(), key=lambda x: -x[1])[:quantos]]


def agrupar(noticias: list[dict], vetores: np.ndarray) -> list[list[dict]]:
    # "leaf" escolhe os grupos pequenos e coesos; o padrão juntava quase tudo num grupo só (teste de 21/12).
    rotulos = HDBSCAN(min_cluster_size=MINIMO_DO_GRUPO, min_samples=2, cluster_selection_method="leaf",
                      copy=True).fit_predict(vetores)
    grupos = {}
    for n, r in zip(noticias, rotulos):
        if r >= 0:
            grupos.setdefault(r, []).append(n)
    return sorted(grupos.values(), key=len, reverse=True)


def relatorio(grupos: list[list[dict]], noticias: list[dict], agora: datetime, dias: int) -> str:
    nomes = {t: r for r, t in taxonomia.TEMA_DO_ROTULO.items()} if hasattr(taxonomia, "TEMA_DO_ROTULO") else {}
    candidatos, outros = [], []
    for g in grupos:
        temas = Counter(tema(n) for n in g)
        principal, vezes = temas.most_common(1)[0]
        fontes = {n["source"].split(" (")[0] for n in g}
        recentes = sum(agora - datetime.fromisoformat(n["publishedAt"]) < timedelta(days=3) for n in g)
        linha = {"g": g, "temas": temas, "fontes": fontes, "recentes": recentes, "termos": termos_do_grupo(g, noticias),
                 "espalhado": vezes / len(g) < ESPALHADO, "sociedade": principal == "sociedade"}
        (candidatos if (linha["espalhado"] or linha["sociedade"]) and len(fontes) >= 2 else outros).append(linha)

    def bloco(c: dict) -> list[str]:
        temas = ", ".join(f"{nomes.get(t, t)} {q}" for t, q in c["temas"].most_common(4))
        motivo = "espalhado por vários temas" if c["espalhado"] else "caiu em Sociedade"
        saida = [f"### {', '.join(c['termos'][:4])}",
                 f"{len(c['g'])} notícias de {len(c['fontes'])} fontes, {c['recentes']} nos últimos 3 dias. "
                 f"Temas atuais: {temas}. Motivo: {motivo}.", ""]
        exemplos = sorted(c["g"], key=lambda n: n["publishedAt"], reverse=True)[:4]
        return saida + [f"- [{n['title']}]({n['url']}) ({n['source']}, {n['publishedAt'][8:10]}/{n['publishedAt'][5:7]})"
                        for n in exemplos] + [""]

    texto = [f"# Temas emergentes ({agora:%d/%m/%Y})", "",
             f"{len(noticias)} notícias dos últimos {dias} dias, {len(grupos)} grupos com pelo menos {MINIMO_DO_GRUPO} notícias "
             f"({sum(len(g) for g in grupos)} notícias agrupadas; as outras não formam grupo).", "",
             "Candidatos: grupos de duas fontes ou mais que a lista de temas espalha (o tema mais comum tem menos de "
             f"{ESPALHADO:.0%} do grupo) ou joga em Sociedade. São só sugestões para revisão.", ""]
    texto += [linha for c in candidatos for linha in bloco(c)] or ["Nenhum candidato neste período.", ""]
    texto += ["## Grupos que a taxonomia já cobre", "",
              "| Palavras | Notícias | Tema principal |", "|---|---|---|"]
    texto += [f"| {', '.join(c['termos'][:4])} | {len(c['g'])} | {nomes.get(c['temas'].most_common(1)[0][0], c['temas'].most_common(1)[0][0])} |"
              for c in outros]
    return "\n".join(texto) + "\n"


def main() -> None:
    opcoes = argparse.ArgumentParser()
    opcoes.add_argument("--dias", type=int, default=14)
    dias = opcoes.parse_args().dias
    base = list(historico.carregar(coleta.PASTA_HISTORICO).values())
    agora = max(datetime.fromisoformat(n["collectedAt"]) for n in base)
    # O arXiv publica centenas de artigos parecidos entre si e formaria grupos só dele.
    noticias = [n for n in base if agora - datetime.fromisoformat(n["publishedAt"]) < timedelta(days=dias)
                and not n["source"].startswith("arXiv")]
    vetores = busca.Busca(noticias, busca.carregar_modelo()).vetores
    texto = relatorio(agrupar(noticias, vetores), noticias, agora, dias)
    RELATORIO.write_text(texto, encoding="utf-8", newline="\n")
    print(texto)


if __name__ == "__main__":
    main()

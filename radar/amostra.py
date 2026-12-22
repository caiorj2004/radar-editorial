"""
Sorteio das notícias que serão rotuladas à mão. Uso: python -m radar.amostra
Para reforçar um tema raro depois, sem sortear de novo: python -m radar.amostra --acrescentar seguranca 15

A amostra é equilibrada por tema, para os temas raros também serem medidos. O tema usado no sorteio
vem tanto da classificação original quanto do LLM, para não favorecer nenhuma das abordagens.
Como é equilibrada, ela não tem as proporções do dia a dia: use F1 por tema, e não só a acurácia.

Cada notícia cai em "ajuste" (pode ser consultada para melhorar prompt e regras) ou "teste"
(só para a medição final). A página de rotulagem não mostra essa divisão nem palpite de modelo.
"""

import json
import random
import sys
from pathlib import Path

from . import coleta, fontes, historico, taxonomia

ARQUIVO = coleta.RAIZ / "avaliacao" / "amostra.jsonl"
TOTAL = 180
AJUSTE = 60
SEMENTE = 42


def sortear(noticias: list[dict], total: int = TOTAL, ajuste: int = AJUSTE, semente: int = SEMENTE) -> list[dict]:
    sorteio = random.Random(semente)
    por_tema = {tema: [] for tema in taxonomia.SECAO_DO_TEMA}
    for n in sorted(noticias, key=lambda n: n["id"]):
        for tema in {n["theme"], n.get("llm", {}).get("theme")} - {None}:
            por_tema[tema].append(n)
    for lista in por_tema.values():
        sorteio.shuffle(lista)

    # Uma de cada tema por rodada, até completar o total ou acabarem as notícias.
    escolhidas = {}
    while len(escolhidas) < total and any(por_tema.values()):
        for lista in por_tema.values():
            while lista:
                n = lista.pop()
                if n["id"] not in escolhidas:
                    escolhidas[n["id"]] = n
                    break
            if len(escolhidas) == total:
                break

    ordem = list(escolhidas.values())
    sorteio.shuffle(ordem)
    return [{
        "id": n["id"],
        "title": n["title"],
        # No Hacker News o texto é só a contagem de pontos; os modelos também não o recebem.
        "summary": n["summary"] if n["source"] != fontes.HACKER_NEWS["nome"] else "",
        "source": n["source"],
        "url": n["url"],
        "split": "ajuste" if i < ajuste else "teste",
    } for i, n in enumerate(ordem)]


def acrescentar(amostra: list[dict], noticias: list[dict], tema: str, quantas: int, semente: int = SEMENTE) -> list[dict]:
    """
    Notícias novas de um tema raro, para juntar ao fim da amostra sem mexer no que já foi rotulado.
    Mesmo critério do sorteio: o tema pode vir da classificação original ou do LLM. Todas vão para "teste",
    porque a parte de ajuste já foi usada para melhorar o prompt. Fica de fora o mesmo fato contado de novo.
    """
    ids = {n["id"] for n in amostra}
    titulos = [historico._palavras(n["title"]) for n in amostra]
    candidatas = [n for n in sorted(noticias, key=lambda n: n["id"])
                  if n["id"] not in ids and tema in {n["theme"], (n.get("llm") or {}).get("theme")}]
    random.Random(f"{semente}-{tema}").shuffle(candidatas)
    novas = []
    for n in candidatas:
        palavras = historico._palavras(n["title"])
        if any(historico.mesma_noticia(palavras, t) for t in titulos):
            continue
        titulos.append(palavras)
        novas.append({"id": n["id"], "title": n["title"],
                      "summary": n["summary"] if n["source"] != fontes.HACKER_NEWS["nome"] else "",
                      "source": n["source"], "url": n["url"], "split": "teste"})
        if len(novas) == quantas:
            break
    return novas


def main(arquivo: Path = ARQUIVO) -> None:
    if sys.argv[1:2] == ["--acrescentar"]:
        tema, quantas = sys.argv[2], int(sys.argv[3])
        if tema not in taxonomia.SECAO_DO_TEMA:
            sys.exit(f"Tema desconhecido: {tema}")
        amostra = [json.loads(linha) for linha in arquivo.read_text(encoding="utf-8").splitlines() if linha.strip()]
        novas = acrescentar(amostra, list(historico.carregar(coleta.PASTA_HISTORICO).values()), tema, quantas)
        with arquivo.open("a", encoding="utf-8", newline="\n") as saida:
            saida.writelines(json.dumps(n, ensure_ascii=False) + "\n" for n in novas)
        print(f"{len(novas)} notícias de {tema} acrescentadas à parte de teste.")
        return
    if arquivo.exists():
        sys.exit(f"{arquivo.name} já existe. Sortear de novo perderia a ligação com os rótulos.")
    amostra = sortear(list(historico.carregar(coleta.PASTA_HISTORICO).values()))
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in amostra),
                       encoding="utf-8", newline="\n")
    print(f"{len(amostra)} notícias sorteadas.")


if __name__ == "__main__":
    main()

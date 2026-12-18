"""
A busca acha a notícia certa? Uso: python avaliar_busca.py (precisa de agente/requirements.txt)

Usa avaliacao/perguntas.jsonl: perguntas escritas com palavras diferentes das dos títulos, cada uma com as notícias que
a respondem. A base fica congelada na data de corte, para o resultado não mudar com notícias novas.
As perguntas sem resposta não entram aqui: servem para ver se o agente admite que não sabe.
"""

import json
from datetime import datetime

from radar import busca, coleta, historico
from radar.amostra import ARQUIVO as AMOSTRA
from rotular import ler

PERGUNTAS = AMOSTRA.parent / "perguntas.jsonl"
CORTE = datetime.fromisoformat("2026-12-17T21:00:00-03:00")
RESULTADO = AMOSTRA.parent / "resultados" / "busca.json"
METODOS = ("palavras", "significado", "hibrida")


def base_congelada() -> list[dict]:
    return [n for n in historico.carregar(coleta.PASTA_HISTORICO).values()
            if datetime.fromisoformat(n["collectedAt"]) <= CORTE]


def medir(perguntas: list[dict], buscar) -> dict:
    """buscar(pergunta) -> ids em ordem (até 10)."""
    posicoes = {}
    for p in perguntas:
        ids = buscar(p["question"])
        posicoes[p["id"]] = next((i + 1 for i, x in enumerate(ids) if x in p["relevant"]), None)
    n = len(perguntas)
    return {"top1": sum(x == 1 for x in posicoes.values()) / n,
            "top5": sum(x is not None and x <= 5 for x in posicoes.values()) / n,
            "mrr": sum(1 / x for x in posicoes.values() if x) / n,
            "missed": [k for k, x in posicoes.items() if x is None or x > 5]}


def main() -> None:
    noticias = base_congelada()
    perguntas = [p for p in ler(PERGUNTAS) if p["relevant"]]
    indice = busca.Busca(noticias, busca.carregar_modelo())
    r = {"model": busca.MODELO, "documents": len(noticias), "questions": len(perguntas), "methods": {
        m: medir(perguntas, lambda q, m=m: [n["id"] for n in indice.buscar(q, 10, m)]) for m in METODOS}}
    RESULTADO.write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(perguntas)} perguntas, {len(noticias)} notícias, {busca.MODELO}\n")
    print("| Método | Em 1º | Entre as 5 primeiras | MRR |\n|---|---|---|---|")
    for m, x in r["methods"].items():
        print(f"| {m} | {100 * x['top1']:.0f}% | {100 * x['top5']:.0f}% | {x['mrr']:.2f} |".replace(".", ","))
    por_id = {p["id"]: p["question"] for p in perguntas}
    for m, x in r["methods"].items():
        print(f"\n{m} não achou:", "; ".join(por_id[i] for i in x["missed"]) or "nada")


if __name__ == "__main__":
    main()

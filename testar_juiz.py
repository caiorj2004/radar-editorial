"""
O juiz de resumos pega erros? Troca um fato em 20 resumos aprovados na conferência manual
(avaliacao/erros_plantados.jsonl) e vê quantos ele aponta, misturados com os outros resumos sem alteração.

Os textos trocados são FALSOS de propósito: servem só para este teste e não aparecem no painel.
Só chama o juiz se os resumos, as trocas ou o prompt dele mudaram; senão usa avaliacao/teste_juiz.json.
"""

import json
import os

from avaliar_resumos import carregar_resumos, versao
from radar import juiz, llm
from radar.amostra import ARQUIVO as AMOSTRA
from rotular import ler

PLANTADOS = AMOSTRA.parent / "erros_plantados.jsonl"
RESULTADO = AMOSTRA.parent / "teste_juiz.json"


def plantar(resumos: list[dict], erros: list[dict]) -> tuple[list[dict], list[dict]]:
    """(resumos com as trocas, erros que ainda se aplicam). Ignora a troca se o resumo mudou."""
    por_id = {e["id"]: e for e in erros}
    saida, usados = [], []
    for x in resumos:
        e = por_id.get(x["id"])
        if e and versao(x["summary"]) == e["version"]:
            x = {**x, "summary": x["summary"].replace(e["right"], e["wrong"])}
            usados.append(e)
        saida.append(x)
    return saida, usados


def relatorio(decisoes: dict, usados: list[dict]) -> str:
    apontado = {i for i, d in decisoes.items() if d["type"] != "nenhum"}
    ids = {e["id"] for e in usados}
    pegos = [e for e in usados if e["id"] in apontado]
    L = ["## Teste do juiz com erros plantados", "",
         f"Pegou **{len(pegos)} de {len(usados)}** erros. Dos {len(decisoes) - len(ids)} resumos sem alteração, "
         f"apontou {len(apontado - ids)}.", "", "| Tipo de erro | Pegou |", "|---|---|"]
    for tipo in dict.fromkeys(e["kind"] for e in usados):
        do_tipo = [e for e in usados if e["kind"] == tipo]
        L.append(f"| {tipo} | {sum(e in pegos for e in do_tipo)} de {len(do_tipo)} |")
    perdidos = [e for e in usados if e not in pegos]
    if perdidos:
        L += ["", "Deixou passar:", *(f"- {e['kind']}: “{e['right']}” virou “{e['wrong']}”" for e in perdidos)]
    return "\n".join(L) + "\n"


def main() -> None:
    resumos, usados = plantar(carregar_resumos(), ler(PLANTADOS))
    if not usados:
        print("Os resumos mudaram: os erros plantados não se aplicam mais.")
        return
    digital = juiz.impressao_digital(resumos)
    guardado = json.loads(RESULTADO.read_text(encoding="utf-8")) if RESULTADO.exists() else {}
    if guardado.get("fingerprint") != digital:
        chave = llm.ler_chave()
        try:
            if not chave:
                raise llm.ChaveInvalida("falta a GROQ_API_KEY")
            decisoes = juiz.julgar(resumos, chave)["items"]
            if len(decisoes) < len(resumos):
                raise llm.LimiteAtingido(f"{len(resumos) - len(decisoes)} resumos sem resposta válida")
        except (llm.LimiteAtingido, llm.ChaveInvalida) as erro:
            print(f"Teste do juiz não concluído: {erro}.")
            return
        guardado = {"fingerprint": digital, "model": juiz.MODELO, "prompt": juiz.PROMPT, "items": decisoes}
        RESULTADO.write_text(json.dumps(guardado, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    texto = relatorio(guardado["items"], usados)
    print(texto)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as arq:
            arq.write("\n" + texto)


if __name__ == "__main__":
    main()

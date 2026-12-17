"""
Portão de qualidade do LLM: roda em toda PR (.github/workflows/avaliar-llm.yml).

  python avaliar_prompt.py --base arquivo.json

1. Se prompt, modelo, temas e amostra são os mesmos de avaliacao/previsoes.json, usa as previsões guardadas,
   sem gastar cota. Se algo mudou, chama o LLM na parte de ajuste (6 chamadas) e grava o arquivo de novo.
2. Compara com as previsões da main (--base), nas mesmas notícias e com os mesmos rótulos.
3. Sai com erro se a qualidade caiu além do limite.

A parte de teste nunca é usada aqui: medi-la a cada PR acabaria ajustando o prompt a ela.
"""

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from radar import coleta, llm, metricas
from radar.amostra import ARQUIVO as AMOSTRA
from rotular import NOMES, ler, ler_rotulos

PREVISOES = AMOSTRA.parent / "previsoes.json"

# Quanto cada medida pode cair em relação à main. O modelo não responde sempre igual: em 17/12/2026, duas execuções
# do mesmo prompt, com lotes diferentes, variaram 0,03 no tema, 0,07 no F1 e 0,05 no local. Os limites ficam acima
# disso. O F1 oscila mais porque vários temas têm só uma notícia entre as 60.
QUEDA_MAXIMA = {"Acerto de tema": 0.07, "F1 macro": 0.12, "Acerto de local": 0.09}


def impressao_digital(noticias: list[dict]) -> str:
    """Muda se mudar qualquer coisa enviada ao LLM: prompt, temas, modelo, parâmetros ou notícias."""
    pedido = json.dumps(llm.montar_pedido(noticias), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(pedido.encode("utf-8")).hexdigest()[:16]


def prever(noticias: list[dict]) -> dict:
    """Classifica as notícias com o prompt atual. Levanta erro se alguma ficar sem resposta."""
    chave = llm.ler_chave()
    if not chave:
        raise RuntimeError("Prompt, modelo ou temas mudaram, e falta a GROQ_API_KEY para avaliar.")
    noticias = [dict(n) for n in noticias]
    agora, tokens = datetime.now(coleta.BRT), 0
    for _ in range(2):  # a segunda volta refaz só o que faltou
        faltam = [n for n in noticias if "llm" not in n]
        for i in range(0, len(faltam), llm.POR_LOTE):
            lote = faltam[i:i + llm.POR_LOTE]
            try:
                resposta = llm.chamar(llm.montar_pedido(lote), chave)
                tokens += (resposta.get("usage") or {}).get("total_tokens") or 0
                llm.ler_resposta(resposta, lote, agora)
            except (llm.LimiteAtingido, llm.ChaveInvalida) as erro:
                raise RuntimeError(f"Avaliação não concluída, {erro}. Rode de novo mais tarde.") from None
            except (ValueError, KeyError, TypeError, IndexError) as erro:
                print(f"Lote com erro: {erro}")
    faltam = sum("llm" not in n for n in noticias)
    if faltam:
        raise RuntimeError(f"Avaliação não concluída: {faltam} notícias sem resposta válida.")
    return {
        "fingerprint": impressao_digital([{k: v for k, v in n.items() if k != "llm"} for n in noticias]),
        "model": llm.MODELO, "prompt": llm.PROMPT, "at": agora.isoformat(timespec="seconds"),
        "tokensPerItem": round(tokens / len(noticias)),
        "items": {n["id"]: {k: n["llm"][k] for k in ("theme", "state", "summary")} for n in noticias},
    }


def medir(previsoes: dict, rotulos: dict) -> dict:
    ids = list(rotulos)
    temas, previstos = [rotulos[i]["theme"] for i in ids], [previsoes["items"][i]["theme"] for i in ids]
    return {
        "Acerto de tema": metricas.acuracia(temas, previstos),
        "F1 macro": metricas.f1_macro(temas, previstos),
        "Acerto de local": metricas.acuracia([rotulos[i]["state"] for i in ids],
                                             [previsoes["items"][i]["state"] for i in ids]),
    }


def quedas(antes: dict, depois: dict) -> list[str]:
    return [nome for nome, limite in QUEDA_MAXIMA.items() if antes[nome] - depois[nome] > limite + 1e-9]


def relatorio(atual: dict, base: dict | None, rotulos: dict, noticias: list[dict]) -> tuple[str, bool]:
    """(texto em Markdown, aprovado)"""
    def num(v):
        return f"{v:.2f}".replace(".", ",")

    depois = medir(atual, rotulos)
    L = ["## Avaliação do LLM", "", f"{len(rotulos)} notícias da parte de ajuste. "
         f"Prompt `{atual['prompt']}`, modelo `{atual['model']}`, {atual['tokensPerItem']} tokens por notícia.", ""]
    if not base:
        L += ["| Medida | Valor |", "|---|---|", *(f"| {n} | {num(v)} |" for n, v in depois.items()), "",
              "Ainda não há referência na `main`: este resultado passa a ser a primeira."]
        return "\n".join(L) + "\n", True

    antes = medir(base, rotulos)
    caiu = quedas(antes, depois)
    L += [f"| Medida | main (`{base['prompt']}`) | Esta PR | Queda aceita | |", "|---|---|---|---|---|"]
    L += [f"| {n} | {num(antes[n])} | {num(depois[n])} | {num(QUEDA_MAXIMA[n])} | {'❌' if n in caiu else '✅'} |" for n in depois]
    if atual["items"] == base["items"]:
        L += ["", "Mesmas previsões da `main`: nada do que é enviado ao LLM mudou."]
    else:
        mudou = {"corrigiu": [], "passou a errar": []}
        for n in noticias:
            real, a, d = rotulos[n["id"]]["theme"], base["items"][n["id"]]["theme"], atual["items"][n["id"]]["theme"]
            if (a == real) != (d == real):
                mudou["corrigiu" if d == real else "passou a errar"].append(
                    f"  - {n['title'][:90]}: {NOMES.get(a, a)} → {NOMES.get(d, d)} (certo: {NOMES.get(real, real)})")
        for nome, linhas in mudou.items():
            L += ["", f"**Temas que {nome} ({len(linhas)})**", *linhas]
    L += ["", "**Reprovado:** caiu além do aceito em " + ", ".join(caiu) + "." if caiu else "**Aprovado.**"]
    return "\n".join(L) + "\n", not caiu


def main() -> None:
    opcoes = argparse.ArgumentParser()
    opcoes.add_argument("--base", type=Path, help="previsoes.json da main")
    base_arquivo = opcoes.parse_args().base

    rotulos = {r["id"]: r for r in ler_rotulos() if r.get("theme")}
    noticias = [n for n in ler(AMOSTRA) if n["split"] == "ajuste" and n["id"] in rotulos]
    rotulos = {n["id"]: rotulos[n["id"]] for n in noticias}
    atual = json.loads(PREVISOES.read_text(encoding="utf-8")) if PREVISOES.exists() else None
    sem_resumo = atual and any("summary" not in x for x in atual["items"].values())  # formato antigo
    if not atual or sem_resumo or atual["fingerprint"] != impressao_digital(noticias):
        print("O que é enviado ao LLM mudou: avaliando de novo.")
        try:
            atual = prever(noticias)
        except RuntimeError as erro:
            sys.exit(str(erro))
        PREVISOES.write_text(json.dumps(atual, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")

    base = None
    if base_arquivo and base_arquivo.exists() and base_arquivo.stat().st_size:
        base = json.loads(base_arquivo.read_text(encoding="utf-8"))
        if set(base["items"]) != set(rotulos):
            print("A amostra mudou: as previsões da main não servem de comparação.")
            base = None
    texto, aprovado = relatorio(atual, base, rotulos, noticias)
    print(texto)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as arq:
            arq.write(texto)
    sys.exit(0 if aprovado else 1)


if __name__ == "__main__":
    main()

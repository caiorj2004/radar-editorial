"""
Avalia as respostas do agente. Uso: python avaliar_agente.py (precisa de GROQ_API_KEY e de agente/requirements.txt)

- perguntas com notícia conhecida: ele respondeu e citou uma das notícias certas?
- perguntas sem resposta na base: ele admitiu que não sabe?
- todas: a resposta é fiel às notícias citadas? (juiz de outro modelo)

Mede só os modelos principais (redator e revisor): o reserva se comporta de outro jeito, e misturar os dois esconderia o efeito de uma mudança.

As respostas ficam em avaliacao/respostas.json. A cota gratuita pode não dar para tudo de uma vez: rodar de novo
continua de onde parou. Mudar prompt ou modelo do agente invalida as respostas guardadas.

Com --guardar (usado pela execução noturna na main), copia o resultado para avaliacao/resultados/agente-<dia>.json,
em que <dia> é o dia em que a versão atual começou a ser medida. A página de rastreamento lê esses arquivos.
"""

import json
import os
import sys
import time
from datetime import datetime

import avaliar_busca
from radar import agente, busca, coleta, historico, juiz, llm
from radar.amostra import ARQUIVO as AMOSTRA
from rotular import ler

RESPOSTAS = AMOSTRA.parent / "respostas.json"
PAUSA = 60  # segundos entre perguntas, para caber em 8 mil tokens por minuto
ORDEM = {"real": 0, "sem resposta": 1}


def guardar(dados: dict) -> None:
    RESPOSTAS.write_text(json.dumps(dados, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def coletar_respostas(perguntas: list[dict], dados: dict, chave: str) -> None:
    faltam = sorted((p for p in perguntas if p["id"] not in dados["answers"]), key=lambda p: ORDEM.get(p["kind"], 2))
    if not faltam:
        return
    # Fatos: base congelada, para o gabarito continuar valendo. Perguntas reais: base de agora, como no uso de verdade.
    modelo, atuais = busca.carregar_modelo(), list(historico.carregar(coleta.PASTA_HISTORICO).values())
    congelada = busca.Busca(avaliar_busca.base_congelada(), modelo)
    recente = busca.Busca(atuais, modelo)
    agora = max(datetime.fromisoformat(n["collectedAt"]) for n in atuais)
    for p in faltam:
        indice, hoje = (recente, agora) if p["kind"] == "real" else (congelada, avaliar_busca.CORTE)
        try:
            r = agente.perguntar(p["question"], indice, chave, hoje, espera=90,
                                  modelos=agente.MODELOS[:1], revisores=agente.REVISORES[:1])
        except (llm.LimiteAtingido, llm.ChaveInvalida) as erro:
            if "HTTP 400" in str(erro):  # o modelo errou o formato duas vezes; não é falta de cota
                print(f"Sem resposta legível em {p['id']}")
                time.sleep(PAUSA)
                continue
            print(f"Parou em {p['id']}: {erro}")
            return
        if not r["revisado"]:
            print(f"Parou em {p['id']}: sem cota no revisor")
            return
        citadas = [r["noticias"][i - 1] for i in dict.fromkeys(i for f in r["frases"] for i in f["fontes"])]
        dados["answers"][p["id"]] = {
            "answered": r["respondeu"], "text": " ".join(f["texto"] for f in r["frases"]),
            "sourced": " ".join(f["texto"] for f in r["frases"] if f["fontes"]), "cited": [n["id"] for n in citadas],
            "evidence": " | ".join(agente.texto_da_fonte(n) for n in citadas), "found": [n["id"] for n in r["noticias"]],
            "searches": r["buscas"], "dropped": r["descartadas"], "review": r["revisao"], "usage": r["uso"]}
        guardar(dados)
        time.sleep(PAUSA)


def julgar(dados: dict, chave: str) -> None:
    # Só as frases com fonte: "não há notícia sobre X" não tem fonte a conferir, e o juiz o tomava por invenção.
    itens = [{"id": k, "title": "", "excerpt": a["evidence"], "summary": a.get("sourced", a["text"])}
             for k, a in dados["answers"].items() if a["answered"] and "judge" not in a]
    if not itens:
        return
    try:
        for k, d in juiz.julgar(itens, chave)["items"].items():
            dados["answers"][k]["judge"] = d
    except (llm.LimiteAtingido, llm.ChaveInvalida) as erro:
        print(f"Juiz parou: {erro}")
    guardar(dados)


def medir(perguntas: list[dict], respostas: dict) -> dict:
    feitas = [(p, respostas[p["id"]]) for p in perguntas if p["id"] in respostas]
    com = [(p, a) for p, a in feitas if p["relevant"]]
    sem = [a for p, a in feitas if p["kind"] == "sem resposta"]
    julgadas = [a for _, a in feitas if "judge" in a]
    return {"done": len(feitas), "total": len(perguntas), "known": len(com),
            "found": sum(bool(set(p["relevant"]) & set(a["found"])) for p, a in com),
            "cited": sum(a["answered"] and bool(set(p["relevant"]) & set(a["cited"])) for p, a in com),
            "unknown": len(sem), "abstained": sum(not a["answered"] for a in sem),
            "judged": len(julgadas), "flagged": sum(a["judge"]["type"] != "nenhum" for a in julgadas),
            "dropped": sum(a["dropped"] for _, a in feitas),
            "fixed": sum(bool(x["depois"]) for _, a in feitas for x in a.get("review", [])),
            "cut": sum(not x["depois"] for _, a in feitas for x in a.get("review", [])),
            "tokens": sum(a["usage"].get("tokens", 0) + a["usage"].get("tokens_revisor", 0) for _, a in feitas) / max(1, len(feitas))}


def relatorio(m: dict) -> str:
    return "\n".join([
        "## Avaliação do agente", "", f"{m['done']} de {m['total']} perguntas respondidas, "
        f"{m['tokens']:.0f} tokens por pergunta.", "", "| Medida | Resultado |", "|---|---|",
        f"| A busca trouxe a notícia certa | {m['found']} de {m['known']} |",
        f"| Respondeu citando a notícia certa | {m['cited']} de {m['known']} |",
        f"| Admitiu não saber, quando não há resposta | {m['abstained']} de {m['unknown']} |",
        f"| Respostas apontadas pelo juiz por fidelidade | {m['flagged']} de {m['judged']} |",
        f"| Frases descartadas pelas conferências em código | {m['dropped']} |",
        f"| Frases corrigidas / cortadas pelo revisor | {m['fixed']} / {m['cut']} |"]) + "\n"


def main() -> None:
    perguntas = ler(avaliar_busca.PERGUNTAS)
    dados = json.loads(RESPOSTAS.read_text(encoding="utf-8")) if RESPOSTAS.exists() else {}
    if dados.get("version") != agente.versao():
        dados = {"version": agente.versao(), "model": agente.MODELOS[0], "answers": {}}
    dados.setdefault("prompt", f"{agente.PROMPT_RESPOSTA}+{agente.PROMPT_REVISAO}"
                              + (f"+{agente.SEGUNDO_REDATOR.split('-')[-1]}" if agente.SEGUNDO_REDATOR else ""))
    dados.setdefault("started", datetime.now(coleta.BRT).strftime("%Y-%m-%d"))
    chave = llm.ler_chave()
    if chave:
        coletar_respostas(perguntas, dados, chave)
        julgar(dados, chave)
    if "--guardar" in sys.argv[1:] and dados["answers"]:
        guardar(dados)
        destino = RESPOSTAS.parent / "resultados" / f"agente-{dados['started']}.json"
        destino.write_text(RESPOSTAS.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    texto = relatorio(medir(perguntas, dados["answers"]))
    print(texto)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as arq:
            arq.write(texto)


if __name__ == "__main__":
    main()

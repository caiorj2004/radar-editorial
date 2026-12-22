"""
Mede o revisor do agente em frases rotuladas à mão (avaliacao/revisor.jsonl), em dois conjuntos:
- "ajuste": 28 frases das respostas de 20/12 (11 com erro). O prompt v3 foi escrito olhando para elas.
- "validacao": 22 frases das respostas de 22/12 (9 com erro). Nunca são usadas para ajustar prompt nem modelo;
  só elas dizem se uma mudança no revisor melhorou de verdade.

Na CI, a PR roda sobre a main mais recente: o trecho de uma notícia pode ter mudado desde a rotulagem
(o catálogo atualiza o número da versão). Por isso as frases evitam detalhes que mudam.

Resultados de 21/12 (prompt v3, raciocínio baixo): gpt-oss-120b 7 de 11 erros com 0 alarme falso real; Nova Pro 4 de 11;
Nova 2 Lite 0 de 11. O revisor continua na Groq.

Uso: python avaliar_revisor.py [--conjunto validacao] [--prompt agente-revisao-v1] [--esforco low] [modelo ...]
"a+b" mede a dupla: a frase conta como apontada se qualquer um dos dois apontar.
As frases vão em grupos de 7, como numa resposta de verdade.
Sem modelos, compara os candidatos a revisor (CANDIDATOS). Modelos do Bedrock levam o prefixo "bedrock/".
"""

import json
import sys
from datetime import datetime

from radar import agente, bedrock, coleta, historico, llm

CASOS = llm.RAIZ / "avaliacao" / "revisor.jsonl"
CANDIDATOS = ["openai/gpt-oss-120b", agente.NOVA_PRO, f"openai/gpt-oss-120b+{agente.NOVA_PRO}"]
POR_GRUPO = 7
HOJE = datetime.fromisoformat("2026-12-20T18:00:00-03:00")


def decidir(modelo: str, casos: list[dict], base: dict, chave: str, prompt: str, esforco: str, uso: dict) -> dict:
    """{índice do caso: decisão} de um modelo."""
    decisoes = {}
    # Ordem fixa e misturada, para cada grupo ter frases certas e erradas.
    ordem = sorted(range(len(casos)), key=lambda i: (i * 11) % len(casos))
    for inicio in range(0, len(ordem), POR_GRUPO):
        grupo = ordem[inicio:inicio + POR_GRUPO]
        itens = [{"n": k, "frase": casos[i]["frase"], "noticias": [agente.texto_da_fonte(base[f]) for f in casos[i]["fontes"]]}
                 for k, i in enumerate(grupo)]
        r = agente._pedir(agente._prompt(prompt, HOJE), json.dumps(itens, ensure_ascii=False), "revisao",
                          agente.ESQUEMA_REVISAO, chave, 90, uso, [modelo], esforco)
        decisoes |= {grupo[d["n"]]: d for d in r["itens"] if 0 <= d["n"] < len(grupo) and d["tipo"] != "nenhum"}
    return decisoes


def medir(decisoes: dict, casos: list[dict]) -> dict:
    pegou = alarme = 0
    detalhes = []
    for i, c in enumerate(casos):
        d = decisoes.get(i)
        pegou += bool(d) and c["esperado"] == "problema"
        alarme += bool(d) and c["esperado"] == "ok"
        if bool(d) != (c["esperado"] == "problema"):
            detalhes.append(f"{c['id']} {'deixou passar' if c['esperado'] == 'problema' else 'alarme falso'}: {c['frase']}"
                            + (f" → {d['problema']}" if d else f" ({c['nota']})"))
    return {"pegou": pegou, "alarme": alarme, "detalhes": detalhes}


def main() -> None:
    args, prompt, conjunto = sys.argv[1:], agente.PROMPT_REVISAO, "validacao"
    esforco = agente.ESFORCO_REVISOR
    while args[:1] in (["--prompt"], ["--esforco"], ["--conjunto"]):
        if args[0] == "--prompt":
            prompt = args[1]
        elif args[0] == "--conjunto":
            conjunto = args[1]
        else:
            esforco = args[1]
        args = args[2:]
    casos = [json.loads(linha) for linha in CASOS.read_text(encoding="utf-8").splitlines() if linha.strip()]
    casos = [c for c in casos if conjunto == "todos" or c["conjunto"] == conjunto]
    base = historico.carregar(coleta.PASTA_HISTORICO)
    chave = llm.ler_chave()
    erros, certos = sum(c["esperado"] == "problema" for c in casos), sum(c["esperado"] == "ok" for c in casos)
    linhas = [f"Conjunto `{conjunto}`, prompt `{prompt}`, raciocínio `{esforco}` (modelos da Groq), "
              f"{erros} frases com erro e {certos} corretas.", "",
              "| Revisor | Erros apontados | Alarmes falsos | Tokens |", "|---|---|---|---|"]
    notas, feitas = [], {}
    for nome in args or CANDIDATOS:
        partes, uso, decisoes = nome.split("+"), {}, {}
        try:
            for modelo in partes:
                if modelo.startswith(bedrock.PREFIXO) and not bedrock.disponivel():
                    raise llm.LimiteAtingido("sem credenciais da AWS")
                if modelo not in feitas:  # a dupla reaproveita a medida de cada um
                    gasto = {}
                    feitas[modelo] = (decidir(modelo, casos, base, chave, prompt, esforco, gasto), gasto.get("tokens", 0))
                decisoes = agente.juntar(decisoes, feitas[modelo][0])
                uso["tokens"] = uso.get("tokens", 0) + feitas[modelo][1]
        except llm.LimiteAtingido as erro:
            linhas.append(f"| {nome} | falhou: {str(erro)[:80]} | | |")
            continue
        m = medir(decisoes, casos)
        linhas.append(f"| {nome} | {m['pegou']} de {erros} | {m['alarme']} de {certos} | {uso['tokens']} |")
        notas += [f"\n**{nome}**"] + [f"- {d}" for d in m["detalhes"]]
    print("\n".join(linhas + notas))


if __name__ == "__main__":
    main()

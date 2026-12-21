"""
Mede o revisor do agente num conjunto fixo de frases (avaliacao/revisor.jsonl): 11 com erro e 17 corretas,
tiradas das respostas reais de 20/12/2026 e rotuladas à mão. Custa uma chamada por modelo.

Na CI, a PR roda sobre a main mais recente: o trecho de uma notícia pode ter mudado desde a rotulagem
(o catálogo atualiza o número da versão). Por isso as frases evitam detalhes que mudam.

Resultados de 21/12 (prompt v3, raciocínio baixo): gpt-oss-120b 7 de 11 erros com 0 alarme falso real; Nova Pro 4 de 11;
Nova 2 Lite 0 de 11. O revisor continua na Groq.

Uso: python avaliar_revisor.py [--prompt agente-revisao-v1] [--esforco low] [modelo ...]
As frases vão em grupos de 7, como numa resposta de verdade.
Sem modelos, compara os candidatos a revisor (CANDIDATOS). Modelos do Bedrock levam o prefixo "bedrock/".
"""

import json
import sys
from datetime import datetime

from radar import agente, bedrock, coleta, historico, llm

CASOS = llm.RAIZ / "avaliacao" / "revisor.jsonl"
CANDIDATOS = ["openai/gpt-oss-120b", "bedrock/us.amazon.nova-pro-v1:0", "bedrock/us.amazon.nova-2-lite-v1:0"]
POR_GRUPO = 7
HOJE = datetime.fromisoformat("2026-12-20T18:00:00-03:00")


def medir(modelo: str, casos: list[dict], base: dict, chave: str, prompt: str, esforco: str) -> dict:
    uso, decisoes = {}, {}
    # Ordem fixa e misturada, para cada grupo ter frases certas e erradas.
    ordem = sorted(range(len(casos)), key=lambda i: (i * 11) % len(casos))
    for inicio in range(0, len(ordem), POR_GRUPO):
        grupo = ordem[inicio:inicio + POR_GRUPO]
        itens = [{"n": k, "frase": casos[i]["frase"], "noticias": [agente.texto_da_fonte(base[f]) for f in casos[i]["fontes"]]}
                 for k, i in enumerate(grupo)]
        r = agente._pedir(agente._prompt(prompt, HOJE), json.dumps(itens, ensure_ascii=False), "revisao",
                          agente.ESQUEMA_REVISAO, chave, 90, uso, [modelo], esforco)
        decisoes |= {grupo[d["n"]]: d for d in r["itens"] if 0 <= d["n"] < len(grupo)}
    pegou = alarme = 0
    detalhes = []
    for i, c in enumerate(casos):
        d = decisoes.get(i, {"tipo": "nenhum", "problema": "(item não devolvido)", "corrigida": ""})
        apontou = d["tipo"] != "nenhum"
        pegou += apontou and c["esperado"] == "problema"
        alarme += apontou and c["esperado"] == "ok"
        if apontou != (c["esperado"] == "problema"):
            detalhes.append(f"{c['id']} {'deixou passar' if c['esperado'] == 'problema' else 'alarme falso'}: {c['frase']}"
                            + (f" → {d['problema']}" if apontou else f" ({c['nota']})"))
    return {"pegou": pegou, "alarme": alarme, "tokens": uso.get("tokens", 0), "detalhes": detalhes}


def main() -> None:
    args, prompt = sys.argv[1:], agente.PROMPT_REVISAO
    esforco = agente.ESFORCO_REVISOR
    while args[:1] in (["--prompt"], ["--esforco"]):
        if args[0] == "--prompt":
            prompt = args[1]
        else:
            esforco = args[1]
        args = args[2:]
    casos = [json.loads(linha) for linha in CASOS.read_text(encoding="utf-8").splitlines() if linha.strip()]
    base = historico.carregar(coleta.PASTA_HISTORICO)
    chave = llm.ler_chave()
    erros, certos = sum(c["esperado"] == "problema" for c in casos), sum(c["esperado"] == "ok" for c in casos)
    linhas = [f"Prompt `{prompt}`, raciocínio `{esforco}` (modelos da Groq), {erros} frases com erro e {certos} corretas.", "",
              "| Modelo | Erros apontados | Alarmes falsos | Tokens |", "|---|---|---|---|"]
    notas = []
    for modelo in args or CANDIDATOS:
        if modelo.startswith(bedrock.PREFIXO) and not bedrock.disponivel():
            linhas.append(f"| {modelo} | sem credenciais da AWS | | |")
            continue
        try:
            m = medir(modelo, casos, base, chave, prompt, esforco)
        except llm.LimiteAtingido as erro:
            linhas.append(f"| {modelo} | falhou: {str(erro)[:80]} | | |")
            continue
        linhas.append(f"| {modelo} | {m['pegou']} de {erros} | {m['alarme']} de {certos} | {m['tokens']} |")
        notas += [f"\n**{modelo}**"] + [f"- {d}" for d in m["detalhes"]]
    print("\n".join(linhas + notas))


if __name__ == "__main__":
    main()

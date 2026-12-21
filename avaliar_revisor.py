"""
Mede o revisor do agente num conjunto fixo de frases (avaliacao/revisor.jsonl): 11 com erro e 17 corretas,
tiradas das respostas reais de 20/12/2026 e rotuladas à mão. Custa uma chamada por modelo.

Uso: python avaliar_revisor.py [--prompt agente-revisao-v1] [modelo ...]
Sem modelos, compara os revisores do agente. Modelos do Bedrock levam o prefixo "bedrock/".
"""

import json
import sys
from datetime import datetime

from radar import agente, bedrock, coleta, historico, llm

CASOS = llm.RAIZ / "avaliacao" / "revisor.jsonl"
CANDIDATOS = ["openai/gpt-oss-120b", "bedrock/us.amazon.nova-pro-v1:0", "bedrock/us.amazon.nova-2-lite-v1:0"]
HOJE = datetime.fromisoformat("2026-12-20T18:00:00-03:00")


def medir(modelo: str, casos: list[dict], base: dict, chave: str, prompt: str) -> dict:
    itens = [{"n": i, "frase": c["frase"], "noticias": [agente.texto_da_fonte(base[f]) for f in c["fontes"]]}
             for i, c in enumerate(casos)]
    uso = {}
    r = agente._pedir(agente._prompt(prompt, HOJE), json.dumps(itens, ensure_ascii=False), "revisao",
                      agente.ESQUEMA_REVISAO, chave, 90, uso, [modelo])
    decisoes = {d["n"]: d for d in r["itens"]}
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
    if args[:1] == ["--prompt"]:
        prompt, args = args[1], args[2:]
    casos = [json.loads(linha) for linha in CASOS.read_text(encoding="utf-8").splitlines() if linha.strip()]
    base = historico.carregar(coleta.PASTA_HISTORICO)
    chave = llm.ler_chave()
    erros, certos = sum(c["esperado"] == "problema" for c in casos), sum(c["esperado"] == "ok" for c in casos)
    linhas = [f"Prompt `{prompt}`, {erros} frases com erro e {certos} corretas.", "",
              "| Modelo | Erros apontados | Alarmes falsos | Tokens |", "|---|---|---|---|"]
    notas = []
    for modelo in args or CANDIDATOS:
        if modelo.startswith(bedrock.PREFIXO) and not bedrock.disponivel():
            linhas.append(f"| {modelo} | sem credenciais da AWS | | |")
            continue
        try:
            m = medir(modelo, casos, base, chave, prompt)
        except llm.LimiteAtingido as erro:
            linhas.append(f"| {modelo} | falhou: {str(erro)[:80]} | | |")
            continue
        linhas.append(f"| {modelo} | {m['pegou']} de {erros} | {m['alarme']} de {certos} | {m['tokens']} |")
        notas += [f"\n**{modelo}**"] + [f"- {d}" for d in m["detalhes"]]
    print("\n".join(linhas + notas))


if __name__ == "__main__":
    main()

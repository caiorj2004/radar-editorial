"""
Compara modelos de redator do agente nas perguntas reais (as do Caio), sem o revisor, para ver o rascunho de cada um.

Cada modelo responde todas as perguntas reais duas vezes: a diferença entre as rodadas do mesmo modelo mostra o ruído,
que precisa ser menor que a diferença entre os modelos para a comparação valer. O juiz (outro LLM) aponta o que a fonte
não diz; as respostas completas ficam em avaliacao/resultados/redatores-<dia>.json para conferência manual.

Uso: python comparar_redator.py [--rodadas 2] [modelo[@prompt] ...]
"modelo@agente-resposta-v5" usa outro prompt do redator. Os resultados são gravados a cada rodada.
"""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import avaliar_busca
from radar import agente, bedrock, busca, coleta, historico, juiz, llm

CANDIDATOS = ["openai/gpt-oss-20b", agente.NOVA_PRO, "openai/gpt-oss-20b@agente-resposta-v5"]
PAUSA = 20


def responder(modelo: str, perguntas: list[dict], indice, hoje, chave: str) -> dict:
    saida = {}
    for p in perguntas:
        try:
            r = agente.perguntar(p["question"], indice, chave, hoje, espera=90, modelos=[modelo], com_revisor=False)
        except (llm.LimiteAtingido, llm.ChaveInvalida, bedrock.SemAcesso) as erro:
            print(f"{modelo} parou em {p['id']}: {str(erro)[:120]}")
            break
        except Exception as erro:  # uma pergunta com problema não derruba a comparação inteira
            print(f"{modelo} falhou em {p['id']}: {type(erro).__name__}: {str(erro)[:120]}")
            continue
        citadas = [r["noticias"][i - 1] for i in dict.fromkeys(i for f in r["frases"] for i in f["fontes"])]
        saida[p["id"]] = {"question": p["question"], "answered": r["respondeu"], "text": " ".join(f["texto"] for f in r["frases"]),
                          "sourced": " ".join(f["texto"] for f in r["frases"] if f["fontes"]),
                          "evidence": " | ".join(agente.texto_da_fonte(n) for n in citadas),
                          "dropped": r["descartadas"], "tokens": r["uso"].get("tokens", 0)}
        time.sleep(PAUSA)
    return saida


def main() -> None:
    args, rodadas = sys.argv[1:], 2
    if args[:1] == ["--rodadas"]:
        rodadas, args = int(args[1]), args[2:]
    modelos = args or CANDIDATOS
    perguntas = [p for p in (json.loads(l) for l in avaliar_busca.PERGUNTAS.read_text(encoding="utf-8").splitlines() if l.strip())
                 if p["kind"] == "real"]
    atuais = list(historico.carregar(coleta.PASTA_HISTORICO).values())
    indice = busca.Busca(atuais, busca.carregar_modelo())
    hoje = max(datetime.fromisoformat(n["collectedAt"]) for n in atuais)
    chave = llm.ler_chave()
    resultado = {"questions": len(perguntas), "runs": {}}
    destino = Path("avaliacao/resultados") / f"redatores-{hoje:%Y-%m-%d}.json"
    padrao = agente.PROMPT_RESPOSTA
    for rodada in range(1, rodadas + 1):
        for nome in modelos:
            modelo, _, prompt = nome.partition("@")
            if modelo.startswith(bedrock.PREFIXO) and not bedrock.disponivel():
                print(f"{modelo}: sem credenciais da AWS")
                continue
            agente.PROMPT_RESPOSTA = prompt or padrao
            respostas = responder(modelo, perguntas, indice, hoje, chave)
            agente.PROMPT_RESPOSTA = padrao
            itens = [{"id": k, "title": "", "excerpt": a["evidence"], "summary": a["sourced"]}
                     for k, a in respostas.items() if a["answered"] and a["sourced"]]
            try:
                for k, d in juiz.julgar(itens, chave)["items"].items():
                    respostas[k]["judge"] = d
            except (llm.LimiteAtingido, llm.ChaveInvalida) as erro:
                print(f"Juiz parou: {erro}")
            resultado["runs"][f"{modelo.split('/')[-1]} ({prompt or padrao}) #{rodada}"] = respostas
            destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    linhas = [f"{len(perguntas)} perguntas reais, sem o revisor.", "",
              "| Redator e rodada | Respondidas | Apontadas pelo juiz | Frases cortadas em código | Tokens por pergunta |",
              "|---|---|---|---|---|"]
    for nome, rs in resultado["runs"].items():
        feitas = list(rs.values())
        resp = [a for a in feitas if a["answered"]]
        julgadas = [a for a in resp if "judge" in a]
        apontadas = sum(a["judge"]["type"] != "nenhum" for a in julgadas)
        linhas.append(f"| {nome} | {len(resp)} de {len(feitas)} | {apontadas} de {len(julgadas)} | "
                      f"{sum(a['dropped'] for a in feitas)} | {round(sum(a['tokens'] for a in feitas) / max(1, len(feitas)))} |")
    print("\n".join(linhas))


if __name__ == "__main__":
    main()

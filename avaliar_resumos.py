"""
Mede a fidelidade dos resumos da parte de ajuste (avaliacao/previsoes.json). Roda nas PRs, depois do portão.

Só chama o juiz se os resumos ou o prompt dele mudaram; senão usa avaliacao/juiz.json.
Por enquanto informa, sem reprovar: o juiz precisa antes ser validado com a conferência manual.
"""

import hashlib
import json
import os

from radar import juiz, llm
from radar.amostra import ARQUIVO as AMOSTRA
from rotular import ler

PREVISOES = AMOSTRA.parent / "previsoes.json"
JUIZ = AMOSTRA.parent / "juiz.json"
REVISADOS = AMOSTRA.parent / "resumos_revisados.jsonl"
MINIMO_CONFERIDOS = 20


def carregar_resumos() -> list[dict]:
    previsoes = json.loads(PREVISOES.read_text(encoding="utf-8"))["items"]
    return [{"id": n["id"], "title": n["title"], "excerpt": n["summary"], "summary": previsoes[n["id"]]["summary"], "url": n["url"]}
            for n in ler(AMOSTRA) if previsoes.get(n["id"], {}).get("summary")]


def versao(resumo: str) -> str:
    """Liga a conferência manual ao texto conferido: se o resumo mudar, ela deixa de valer."""
    return hashlib.sha256(resumo.encode("utf-8")).hexdigest()[:12]


def conferidos(resumos: list[dict], decisoes: dict) -> dict:
    """{id: fiel} das conferências manuais que ainda valem."""
    atual = {x["id"]: versao(x["summary"]) for x in resumos}
    return {r["id"]: r["faithful"] for r in ler(REVISADOS)
            if r["id"] in decisoes and atual.get(r["id"]) == r["version"] and r["faithful"] is not None}


def relatorio(resumos: list[dict], julgado: dict, humano: dict) -> str:
    decisoes = julgado["items"]
    apontados = [x for x in resumos if decisoes.get(x["id"], {}).get("type", "nenhum") != "nenhum"]
    L = ["## Fidelidade dos resumos", "",
         f"{len(decisoes)} resumos julgados por `{julgado['model']}`, prompt `{julgado['prompt']}`. "
         f"**{len(apontados)} apontados** ({100 * len(apontados) / len(decisoes):.0f}%).", ""]
    if humano:
        c = juiz.comparar(decisoes, humano)
        L += [f"Conferência manual de {len(humano)}: o juiz acertou {c['certo_infiel'] + c['certo_fiel']}, "
              f"deu {c['alarme_falso']} alarmes falsos e deixou passar {c['deixou_passar']}."]
        if len(humano) < MINIMO_CONFERIDOS:
            L += [f"Faltam conferências para estimar a taxa real (mínimo de {MINIMO_CONFERIDOS})."]
        elif c["taxa_infieis"] is not None:
            L += [f"Estimativa corrigida de resumos infiéis: **{100 * c['taxa_infieis']:.0f}%**, "
                  f"podendo chegar a {100 * c['taxa_maxima']:.0f}% (95%)."]
        if not c["certo_infiel"] + c["deixou_passar"]:
            L += ["Nenhum erro real na conferência: ainda não dá para saber se o juiz pegaria um."]
    else:
        L += ["O juiz ainda não foi validado com conferência manual: trate esse número como provisório."]
    codigo = [(x, a) for x in resumos if (a := juiz.verificar(x))]
    L += ["", f"Checagens por código: {len(codigo)} com aviso."]
    L += [f"- {x['title'][:80]}: {'; '.join(a)}" for x, a in codigo]
    return "\n".join(L) + "\n"


def main() -> None:
    resumos = carregar_resumos()
    if not resumos:
        print("Sem resumos em previsoes.json.")
        return
    julgado = json.loads(JUIZ.read_text(encoding="utf-8")) if JUIZ.exists() else None
    digital = juiz.impressao_digital(resumos)
    texto = None
    if not julgado or julgado["fingerprint"] != digital:
        chave = llm.ler_chave()
        try:
            if not chave:
                raise llm.ChaveInvalida("falta a GROQ_API_KEY")
            resultado = juiz.julgar(resumos, chave)
            if len(resultado["items"]) < len(resumos):
                raise llm.LimiteAtingido(f"{len(resumos) - len(resultado['items'])} resumos sem resposta válida")
            julgado = {"fingerprint": digital, "model": juiz.MODELO, "prompt": juiz.PROMPT,
                       "tokensPerItem": round(resultado["tokens"] / len(resumos)), "items": resultado["items"]}
            JUIZ.write_text(json.dumps(julgado, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        except (llm.LimiteAtingido, llm.ChaveInvalida) as erro:
            texto = f"## Fidelidade dos resumos\n\n**Não avaliada nesta execução:** {erro}.\n"
    if texto is None:
        texto = relatorio(resumos, julgado, conferidos(resumos, julgado["items"]))
    # No log das PRs não sai o que o juiz disse de cada resumo, para não influenciar quem vai conferir.
    print(texto)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as arq:
            arq.write("\n" + texto)


if __name__ == "__main__":
    main()

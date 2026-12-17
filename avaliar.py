"""
Compara as abordagens de classificação com os rótulos manuais.

  python avaliar.py           parte de ajuste: use à vontade para melhorar prompt e regras
  python avaliar.py --teste   parte de teste: só para o resultado final

Grava avaliacao/resultados/<parte>-<prompt>.json e .md. Precisa de: pip install -r avaliacao/requirements.txt
"""

import json
import sys
import time
from datetime import datetime

from radar import classificacao, coleta, historico, llm, metricas, supervisionado
from radar.amostra import ARQUIVO as AMOSTRA
from rotular import NOMES, ler, ler_rotulos

RESULTADOS = AMOSTRA.parent / "resultados"
# US$ por milhão de tokens (entrada, saída), preço de tabela da Groq consultado em 16/12/2026.
PRECOS = {"openai/gpt-oss-120b": (0.33, 0.71), "openai/gpt-oss-20b": (0.17, 0.36)}


def linha_de_base(n: dict) -> str:
    """Tema da fonte ou, sem ele, as palavras-chave de hoje: o histórico pode ter sido classificado por versão antiga."""
    if n["classifiedBy"]["theme"] == "fonte" or n["section"] != "geral":
        return n["theme"]
    return classificacao.detectar_tema(n["title"], n["summary"], "economia" if n["source"] == "IBGE Notícias" else "sociedade")


def custo_llm(chamadas: list[dict]) -> dict:
    """Custo e tempo médios por notícia, das chamadas registradas na coleta."""
    certas = [c for c in chamadas if c["ok"] and c["done"] and c["model"] == llm.MODELO and c["prompt"] == llm.PROMPT]
    if not certas:
        return {}
    n = sum(c["done"] for c in certas)
    entrada, saida = PRECOS[llm.MODELO]
    return {"usdPor1000": 1000 * sum(c["tokensIn"] * entrada + c["tokensOut"] * saida for c in certas) / 1e6 / n,
            "msPorNoticia": 1000 * sum(c["groqTime"] for c in certas) / n,
            "falhas": sum(not c["ok"] for c in chamadas), "chamadas": len(chamadas)}


def cronometrar(funcao, itens: list) -> tuple[list, float]:
    inicio = time.perf_counter()
    saida = funcao(itens)
    return saida, 1000 * (time.perf_counter() - inicio) / len(itens)


def prever(noticias: list[dict], base: dict, amostra: list[dict], rotulos: dict) -> dict:
    """{abordagem: {"temas": [...], "locais": [...] ou None, "custo": {...}}}"""
    so_palavras, ms_palavras = cronometrar(
        lambda ns: [classificacao.detectar_tema(n["title"], n["summary"]) for n in ns], noticias)
    textos, temas, pesos = supervisionado.montar_treino(base, amostra, rotulos)
    modelo = supervisionado.treinar(textos, temas, pesos)
    _, ms_modelo = cronometrar(lambda ns: modelo.predict([supervisionado.texto(n) for n in ns]), noticias)
    do_modelo = supervisionado.prever(noticias, base, amostra, rotulos)
    locais = [n["state"] for n in noticias]
    return {
        "Só palavras-chave": {"temas": so_palavras, "locais": None,
                              "custo": {"usdPor1000": 0, "msPorNoticia": ms_palavras}},
        "Editoria da fonte + palavras-chave": {"temas": [linha_de_base(n) for n in noticias], "locais": locais,
                                               "custo": {"usdPor1000": 0, "msPorNoticia": ms_palavras}},
        "TF-IDF + regressão logística": {"temas": do_modelo, "locais": None, "treino": supervisionado.cobertura(temas),
                                         "custo": {"usdPor1000": 0, "msPorNoticia": ms_modelo}},
        "LLM": {"temas": [n["llm"]["theme"] for n in noticias], "locais": [n["llm"]["state"] for n in noticias],
                "custo": custo_llm(ler(llm.REGISTRO))},
    }


def medir(previsao: dict, rotulos: list[dict]) -> dict:
    reais, previstos = [r["theme"] for r in rotulos], previsao["temas"]
    aceitos = [p if p == r.get("alsoTheme") else r["theme"] for r, p in zip(rotulos, previstos)]
    saida = {
        "f1Macro": metricas.f1_macro(reais, previstos),
        "f1Macro95": metricas.intervalo(
            lambda ix: metricas.f1_macro([reais[i] for i in ix], [previstos[i] for i in ix]), len(reais)),
        "accuracy": metricas.acuracia(reais, previstos),
        "accuracyAccepted": metricas.acuracia(aceitos, previstos),
        "perTheme": metricas.f1_por_tema(reais, previstos),
        "confusion": metricas.confusoes(reais, previstos),
        "cost": previsao["custo"],
    }
    if previsao["locais"]:
        saida["stateAccuracy"] = metricas.acuracia([r["state"] for r in rotulos], previsao["locais"])
    if "treino" in previsao:
        saida["training"] = previsao["treino"]
    return saida


def diferenca(a: dict, b: dict, rotulos: list[dict]) -> tuple[float, float]:
    """Intervalo de 95% de F1(a) - F1(b), nas mesmas notícias. Se contém zero, não dá para dizer qual é melhor."""
    reais = [r["theme"] for r in rotulos]

    def calcular(ix):
        certos = [reais[i] for i in ix]
        return (metricas.f1_macro(certos, [a["temas"][i] for i in ix])
                - metricas.f1_macro(certos, [b["temas"][i] for i in ix]))
    return metricas.intervalo(calcular, len(reais))


def relatorio(r: dict) -> str:
    def pct(v):
        return f"{100 * v:.0f}%"

    def num(v, casas=2):
        return f"{v:.{casas}f}".replace(".", ",")

    L = [f"# Resultado: parte de {r['split']}", "",
         f"{r['n']} notícias rotuladas à mão. LLM: `{r['model']}`, prompt `{r['prompt']}`. Gerado em {r['at'][:10]}.", "",
         "| Abordagem | F1 macro (IC 95%) | Acurácia | Com “também aceito” | Local | US$ por mil | ms por notícia |",
         "|---|---|---|---|---|---|---|"]
    for nome, m in r["approaches"].items():
        c = m["cost"]
        L.append(f"| {nome} | **{num(m['f1Macro'])}** ({num(m['f1Macro95'][0])} a {num(m['f1Macro95'][1])}) | "
                 f"{pct(m['accuracy'])} | {pct(m['accuracyAccepted'])} | "
                 f"{pct(m['stateAccuracy']) if 'stateAccuracy' in m else '—'} | "
                 f"{num(c['usdPor1000']) if c else '—'} | {num(c['msPorNoticia'], 1) if c else '—'} |")
    L += ["", "O tempo do LLM é só o processamento na Groq, sem a rede. A amostra é equilibrada por tema, "
          "então a acurácia não é a esperada no dia a dia.", "", "## LLM contra as outras", ""]
    for nome, (baixo, alto) in r["llmMinus"].items():
        leitura = "o LLM é melhor" if baixo > 0 else "o LLM é pior" if alto < 0 else "sem diferença clara"
        L.append(f"- **{nome}:** diferença de F1 entre {num(baixo)} e {num(alto)} ({leitura})")
    for m in r["approaches"].values():
        if "training" in m:
            poucos = [f"{NOMES.get(x, x)} ({m['training'].get(x, 0)})" for x in m["perTheme"] if m["training"].get(x, 0) < 10]
            L += ["", f"O modelo supervisionado treinou com {sum(m['training'].values())} notícias."
                  + (f" Temas com menos de 10 exemplos, em que ele sai prejudicado: {', '.join(poucos)}." if poucos else "")]
    nomes = list(r["approaches"])
    L += ["", "## F1 por tema", "", "| Tema | Notícias | " + " | ".join(nomes) + " |", "|---|---|" + "---|" * len(nomes)]
    for tema, m in r["approaches"][nomes[0]]["perTheme"].items():
        aviso = " ⚠" if m["support"] < 5 else ""
        L.append(f"| {NOMES.get(tema, tema)}{aviso} | {m['support']} | "
                 + " | ".join(num(a["perTheme"][tema]["f1"]) for a in r["approaches"].values()) + " |")
    L += ["", "⚠ Menos de 5 notícias: o valor não é confiável.", "", "## Confusões mais comuns", ""]
    for nome, m in r["approaches"].items():
        erros = sorted(((q, a, b) for a, linha in m["confusion"].items() for b, q in linha.items() if a != b), reverse=True)
        L.append(f"- **{nome}:** " + ("; ".join(f"{NOMES.get(a, a)} → {NOMES.get(b, b)} ({q})" for q, a, b in erros[:5])
                                      or "nenhuma"))
    return "\n".join(L) + "\n"


def avaliar(parte: str, base: dict, amostra: list[dict], rotulos: dict) -> dict:
    escolhidas = [n for n in amostra if n["split"] == parte and rotulos.get(n["id"], {}).get("theme")]
    if not escolhidas:
        raise ValueError(f"Nenhum rótulo na parte de {parte}. Rode: python rotular.py")
    sem_llm = sum("llm" not in base.get(n["id"], {}) for n in escolhidas)
    if sem_llm:
        raise ValueError(f"{sem_llm} notícias ainda não passaram pelo LLM. Espere as próximas coletas e faça git pull.")
    outros = {(base[n["id"]]["llm"]["model"], base[n["id"]]["llm"]["prompt"]) for n in escolhidas}
    if outros != {(llm.MODELO, llm.PROMPT)}:
        raise ValueError(f"A amostra foi classificada com outra versão do LLM: {sorted(outros)}")
    noticias = [base[n["id"]] for n in escolhidas]
    corretos = [rotulos[n["id"]] for n in escolhidas]
    previsoes = prever(noticias, base, amostra, rotulos)
    return {
        "split": parte, "n": len(noticias), "model": llm.MODELO, "prompt": llm.PROMPT,
        "at": datetime.now(coleta.BRT).isoformat(timespec="seconds"),
        "approaches": {nome: medir(p, corretos) for nome, p in previsoes.items()},
        "llmMinus": {nome: diferenca(previsoes["LLM"], p, corretos) for nome, p in previsoes.items() if nome != "LLM"},
    }


def main() -> None:
    parte = "teste" if "--teste" in sys.argv else "ajuste"
    try:
        r = avaliar(parte, historico.carregar(coleta.PASTA_HISTORICO), ler(AMOSTRA), {x["id"]: x for x in ler_rotulos()})
    except ValueError as erro:
        sys.exit(str(erro))
    except ModuleNotFoundError:
        sys.exit("Falta o scikit-learn. Rode: pip install -r avaliacao/requirements.txt")
    RESULTADOS.mkdir(parents=True, exist_ok=True)
    nome = f"{parte}-{r['prompt']}"  # um arquivo por prompt, para acompanhar a evolução
    (RESULTADOS / f"{nome}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    (RESULTADOS / f"{nome}.md").write_text(relatorio(r), encoding="utf-8", newline="\n")
    print(relatorio(r))


if __name__ == "__main__":
    main()

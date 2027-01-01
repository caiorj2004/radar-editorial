"""
Resumo das chamadas ao LLM para a página de rastreamento (site/rastreamento.html).

Lê dados/llm/chamadas.jsonl (uma linha por lote da coleta) e o histórico, e grava site/dados/rastreamento.json:
tokens por dia frente à cota, falhas, tempo de resposta, notícias à espera do LLM e situação das fontes na última coleta.
Também junta os resultados das avaliações guardadas em avaliacao/, para a qualidade aparecer ao lado do custo.
"""

import json
import os
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from . import historico, llm

ARQUIVO = llm.RAIZ / "site" / "dados" / "rastreamento.json"
DIAS = 14
LIMITE_GROQ_POR_DIA = 200_000  # plano gratuito, por modelo
AVALIACAO = llm.RAIZ / "avaliacao"


def _quantil(valores: list[float], q: float) -> float | None:
    if not valores:
        return None
    ordenados = sorted(valores)
    return round(ordenados[min(len(ordenados) - 1, int(q * len(ordenados)))], 2)


def resumir(chamadas: list[dict], base: dict, fontes: list[dict], agora: datetime) -> dict:
    inicio = (agora - timedelta(days=DIAS - 1)).date()
    if chamadas:  # sem dias vazios antes do primeiro registro
        inicio = max(inicio, min(datetime.fromisoformat(c["at"]).date() for c in chamadas))
    por_dia = defaultdict(lambda: {"chamadas": 0, "falhas": 0, "tokensIn": 0, "tokensOut": 0, "noticias": 0, "segundos": []})
    usados_24h = 0
    for c in chamadas:
        quando = datetime.fromisoformat(c["at"])
        tokens = (c.get("tokensIn") or 0) + (c.get("tokensOut") or 0)
        if agora - quando < timedelta(days=1):
            usados_24h += tokens
        if quando.date() < inicio:
            continue
        d = por_dia[quando.date().isoformat()]
        d["chamadas"] += 1
        d["falhas"] += not c.get("ok")
        d["tokensIn"] += c.get("tokensIn") or 0
        d["tokensOut"] += c.get("tokensOut") or 0
        d["noticias"] += c.get("done") or 0
        if c.get("ok") and c.get("groqTime"):
            d["segundos"].append(c["groqTime"])
    dias = []
    for i in range((agora.date() - inicio).days + 1):
        dia = (inicio + timedelta(days=i)).isoformat()
        d = por_dia.get(dia, {"chamadas": 0, "falhas": 0, "tokensIn": 0, "tokensOut": 0, "noticias": 0, "segundos": []})
        dias.append({"dia": dia, **{k: v for k, v in d.items() if k != "segundos"},
                     "mediana": _quantil(d["segundos"], 0.5), "p95": _quantil(d["segundos"], 0.95)})
    amostra = llm.ler_amostra()
    pendentes = [n for n in base.values() if llm.pendente(n, amostra)]
    prompts = defaultdict(int)
    for n in base.values():
        prompts[(n.get("llm") or {}).get("prompt", "sem LLM")] += 1
    falhas = [{"at": c["at"], "model": c["model"], "error": c.get("error", "")[:160]} for c in chamadas if not c.get("ok")]
    return {
        "updatedAt": agora.isoformat(timespec="seconds"),
        "modelo": llm.MODELO, "prompt": llm.PROMPT,
        "cota": {"usados24h": usados_24h, "orcamentoColeta": llm.TOKENS_DA_COLETA_POR_DIA, "limite": LIMITE_GROQ_POR_DIA},
        "dias": dias,
        "pendentes": len(pendentes),
        "noticias": len(base),
        "prompts": dict(sorted(prompts.items(), key=lambda x: -x[1])),
        "falhas": falhas[-10:][::-1],
        "fontes": fontes,
        "qualidade": qualidade(),
    }


def _ler_json(caminho: Path):
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _ler_jsonl(caminho: Path) -> list[dict]:
    if not caminho.exists():
        return []
    return [json.loads(linha) for linha in caminho.read_text(encoding="utf-8").splitlines() if linha.strip()]


# O que mudou no agente antes de cada medição. Uma linha nova a cada medição completa.
MUDANCAS_AGENTE = {
    "2026-12-18": "Planejamento das buscas (v2)",
    "2026-12-19": "Lê o trecho da fonte; a pergunta original sempre entra na busca",
    "2026-12-20": "Revisor gpt-oss-120b e dicionário de termos",
    "2026-12-22": "Revisor confere quem, quando, certeza e acréscimo (v3)",
    "2026-12-23": "Redator sem comentário final e com o verbo da fonte (v4)",
    "2026-12-25": "Avisa nome sem notícia, preserva o alcance e mostra números divergentes (v5)",
}
# Medições novas: pelo prompt do redator gravado no resultado, porque o dia só se sabe quando a execução noturna roda.
MUDANCAS_PROMPT = {
    "agente-resposta-v6": "Busca o nome raro que ficou de fora, refaz resposta em inglês, vale a notícia mais recente (v6)",
    "agente-resposta-v6+agente-revisao-v4": "Garantias em código: trecho cortado, fonte só com título, relato e números divergentes avisados ao revisor",
    "bedrock/us.amazon.nova-pro-v1:0|agente-resposta-v6+agente-revisao-v4": "Redator Nova Pro (AWS Bedrock) no lugar do gpt-oss-20b, com as garantias em código",
    "bedrock/us.amazon.nova-pro-v1:0|agente-resposta-v7+agente-revisao-v4": "Responde quando a notícia traz parte do fato; corta texto corrompido (v7)",
    "bedrock/us.amazon.nova-pro-v1:0|agente-resposta-v7+agente-revisao-v4+20b": "Quando o Nova Pro não responde, o gpt-oss-20b tenta com as mesmas notícias",
}


def qualidade(pasta: Path = AVALIACAO) -> dict:
    """Últimos resultados de cada avaliação. O que não existe fica de fora."""
    saida = {"classificacao": [], "agente": []}
    for arquivo in sorted(pasta.glob("resultados/ajuste-classificacao-*.json")):
        r = _ler_json(arquivo)
        if not r:
            continue
        llm_ = r["approaches"]["LLM"]
        sem_llm = max((a["f1Macro"], nome) for nome, a in r["approaches"].items() if nome != "LLM")
        saida["classificacao"].append({"prompt": r["prompt"], "at": r["at"], "n": r["n"], "f1": llm_["f1Macro"],
                                       "f1ic": llm_["f1Macro95"], "tema": llm_["accuracy"], "local": llm_.get("stateAccuracy"),
                                       "semLlm": sem_llm[0], "semLlmNome": sem_llm[1]})
    busca_ = _ler_json(pasta / "resultados" / "busca.json")
    if busca_:
        saida["busca"] = {"perguntas": busca_["questions"],
                          "metodos": {m: {"top1": v["top1"], "top5": v["top5"]} for m, v in busca_["methods"].items()}}
    revisados = _ler_jsonl(pasta / "resumos_revisados.jsonl")
    juiz_ = _ler_json(pasta / "juiz.json")
    if revisados or juiz_:
        saida["resumos"] = {"conferidos": len(revisados), "comErro": sum(not r.get("faithful", True) for r in revisados),
                            "julgados": len((juiz_ or {}).get("items", {})),
                            "apontados": sum(x.get("type") != "nenhum" for x in (juiz_ or {}).get("items", {}).values())}
    perguntas = {p["id"]: p for p in _ler_jsonl(pasta / "perguntas.jsonl")}
    for arquivo in sorted(pasta.glob("resultados/agente-*.json")):
        resultado = _ler_json(arquivo) or {}
        respostas = resultado.get("answers", {})
        feitas = [(perguntas[k], a) for k, a in respostas.items() if k in perguntas]
        com = [(p, a) for p, a in feitas if p.get("relevant")]
        sem = [(p, a) for p, a in feitas if p["kind"] == "sem resposta"]
        reais = [(p, a) for p, a in feitas if p["kind"] == "real"]
        respondidas = [a for _, a in feitas if a["answered"] and "judge" in a]
        saida["agente"].append({
            "dia": arquivo.stem.removeprefix("agente-"), "perguntas": len(feitas),
            "mudanca": MUDANCAS_AGENTE.get(arquivo.stem.removeprefix("agente-")) or MUDANCAS_PROMPT.get(f"{resultado.get('model')}|{resultado.get('prompt')}") or MUDANCAS_PROMPT.get(resultado.get("prompt"), ""),
            "tokens": round(sum(a.get("usage", {}).get("tokens", 0) + a.get("usage", {}).get("tokens_revisor", 0)
                                for _, a in feitas) / max(1, len(feitas))),
            "fatos": [sum(a["answered"] and bool(set(p["relevant"]) & set(a["cited"])) for p, a in com), len(com)],
            "naoSei": [sum(not a["answered"] for _, a in sem), len(sem)],
            "reais": [sum(a["answered"] for _, a in reais), len(reais)],
            "apontadas": [sum((a["judge"] or {}).get("type", "nenhum") != "nenhum" for a in respondidas), len(respondidas)]})
    return saida


def uso_do_agente(anterior: dict | None, agora: datetime) -> dict | None:
    """Totais por dia do uso real da página do agente, lidos do Postgres (radar/registro.py).

    Só totais: nenhum visitante ou pergunta sai do banco. Sem DATABASE_URL, ou se o banco falhar, fica o que a
    página já mostrava, para que uma publicação sem acesso ao banco não apague os números."""
    if not os.environ.get("DATABASE_URL"):
        return anterior
    try:
        from . import registro
        return {"atualizado": agora.isoformat(timespec="seconds"), "dias": registro.Registro().resumo(60),
                "limites": {"porVisitante": registro.POR_VISITANTE, "porDia": registro.POR_DIA}}
    except Exception as erro:
        print(f"Uso do agente: não foi possível ler o registro ({type(erro).__name__})", flush=True)
        return anterior


def gravar(base: dict, fontes: list[dict], agora: datetime, registro: Path = llm.REGISTRO, arquivo: Path = ARQUIVO) -> dict:
    chamadas = []
    if registro.exists():
        chamadas = [json.loads(linha) for linha in registro.read_text(encoding="utf-8").splitlines() if linha.strip()]
    dados = resumir(chamadas, base, fontes, agora)
    dados["uso"] = uso_do_agente((_ler_json(arquivo) or {}).get("uso"), agora)
    historico._gravar(arquivo, json.dumps(dados, ensure_ascii=False, separators=(",", ":")))
    return dados

"""
Resumo das chamadas ao LLM para a página de rastreamento (site/rastreamento.html).

Lê dados/llm/chamadas.jsonl (uma linha por lote da coleta) e o histórico, e grava site/dados/rastreamento.json:
tokens por dia frente à cota, falhas, tempo de resposta, notícias à espera do LLM e situação das fontes na última coleta.
"""

import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from . import historico, llm

ARQUIVO = llm.RAIZ / "site" / "dados" / "rastreamento.json"
DIAS = 14
LIMITE_GROQ_POR_DIA = 200_000  # plano gratuito, por modelo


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
    }


def gravar(base: dict, fontes: list[dict], agora: datetime, registro: Path = llm.REGISTRO, arquivo: Path = ARQUIVO) -> dict:
    chamadas = []
    if registro.exists():
        chamadas = [json.loads(linha) for linha in registro.read_text(encoding="utf-8").splitlines() if linha.strip()]
    dados = resumir(chamadas, base, fontes, agora)
    historico._gravar(arquivo, json.dumps(dados, ensure_ascii=False, separators=(",", ":")))
    return dados

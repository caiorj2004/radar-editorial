"""
Classificação e resumo por LLM (Groq).

- Processa em lotes o que ainda não passou pelo LLM ou passou com uma lista de temas antiga.
  Prompt novo só refaz a amostra de avaliação, para ser medido sem gastar a cota com todo o histórico.
  Primeiro a amostra de avaliação, depois as demais, das mais novas para as mais antigas.
- O resultado fica em n["llm"], com modelo e prompt usados. O tema original (fonte ou palavras-chave)
  continua guardado, para as abordagens poderem ser comparadas depois.
- Cada chamada é registrada em dados/llm/chamadas.jsonl (tokens, latência, situação).
- Sem GROQ_API_KEY, nada acontece e o painel segue com a classificação original.
"""

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from . import fontes, taxonomia

RAIZ = Path(__file__).resolve().parent.parent
REGISTRO = RAIZ / "dados" / "llm" / "chamadas.jsonl"
AMOSTRA = RAIZ / "avaliacao" / "amostra.jsonl"

URL = "https://api.groq.com/openai/v1/chat/completions"
MODELO = "openai/gpt-oss-120b"
PROMPT = "classificacao-v5"  # arquivo em prompts/. Mudou o texto? Crie a v2, não edite a v1.

# Plano gratuito da Groq (dez/2026), por modelo: 100 chamadas e 200 mil tokens por dia, 8 mil tokens por minuto.
# O que aperta são os tokens: um lote usa uns 4 mil. A coleta fica com parte da cota, contada nas últimas 24 horas,
# e o resto sobra para o portão de qualidade, que usa uns 24 mil quando o prompt muda.
TOKENS_DA_COLETA_POR_DIA = 130_000
TOKENS_POR_LOTE = 4_000
POR_LOTE = 10
LOTES_POR_EXECUCAO = 10
TOKENS_POR_MINUTO = 7000
ESPERA_MAXIMA = 120


class LimiteAtingido(Exception):
    """Cota esgotada: para agora e continua na próxima coleta."""


class ChaveInvalida(Exception):
    pass


def ler_chave() -> str:
    """Da variável de ambiente ou, no computador, do arquivo .env (que não vai para o Git)."""
    chave = os.environ.get("GROQ_API_KEY", "").strip()
    env = RAIZ / ".env"
    if not chave and env.exists():
        for linha in env.read_text(encoding="utf-8-sig").splitlines():
            nome, _, valor = linha.partition("=")
            if nome.strip() == "GROQ_API_KEY":
                chave = valor.strip().strip("\"'")
    return chave


def montar_prompt() -> str:
    texto = (RAIZ / "prompts" / f"{PROMPT}.md").read_text(encoding="utf-8")
    return texto.replace("{temas}", taxonomia.descrever())


def tem_trecho(n: dict) -> bool:
    """O texto do Hacker News é só a contagem de pontos, não serve para resumir."""
    return bool(n["summary"]) and n["source"] != fontes.HACKER_NEWS["nome"]


def _esquema() -> dict:
    campos = {
        "n": {"type": "integer"},
        "tema": {"type": "string", "enum": list(taxonomia.TEMA_DO_ROTULO)},
        "local": {"type": "string", "enum": taxonomia.LOCAIS},
        "resumo": {"type": "string"},
    }
    item = {"type": "object", "properties": campos, "required": list(campos), "additionalProperties": False}
    return {"type": "object", "properties": {"noticias": {"type": "array", "items": item}},
            "required": ["noticias"], "additionalProperties": False}


def montar_pedido(lote: list[dict]) -> dict:
    noticias = [{"n": i, "fonte": n["source"], "titulo": n["title"], "trecho": n["summary"] if tem_trecho(n) else ""}
                for i, n in enumerate(lote)]
    return {
        "model": MODELO,
        "temperature": 0,
        "reasoning_effort": "low",
        "max_completion_tokens": 4000,
        "messages": [{"role": "system", "content": montar_prompt()},
                     {"role": "user", "content": json.dumps(noticias, ensure_ascii=False)}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "noticias", "strict": True, "schema": _esquema()}},
    }


def chamar(pedido: dict, chave: str, espera_maxima: int = ESPERA_MAXIMA) -> dict:
    cabecalhos = {"Authorization": f"Bearer {chave}", "Content-Type": "application/json",
                  "User-Agent": f"RadarEditorial/1.0 (+{fontes.REPOSITORIO})"}
    refez = False
    for _ in range(4):
        req = urllib.request.Request(URL, data=json.dumps(pedido).encode("utf-8"), headers=cabecalhos)
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as erro:
            if erro.code in (401, 403):
                raise ChaveInvalida(f"A Groq recusou a chave (HTTP {erro.code}).") from None
            if erro.code == 429:
                espera = float(erro.headers.get("retry-after") or 30)
                if espera > espera_maxima:
                    raise LimiteAtingido(f"nova tentativa só em {espera / 60:.0f} min") from None
                time.sleep(espera + 1)
            elif erro.code >= 500:
                time.sleep(5)
            else:
                corpo = erro.read().decode("utf-8", "replace")
                detalhe = corpo[:300]
                if refez or not any(c in corpo for c in ("json_validate_failed", "output_parse_failed")):
                    raise ValueError(f"HTTP {erro.code}: {detalhe}") from None
                # Às vezes o modelo erra o JSON. Com temperatura 0 erraria igual, então varia um pouco, uma vez só.
                refez, pedido = True, {**pedido, "temperature": 0.3}
    raise LimiteAtingido("a Groq continuou recusando depois de 4 tentativas")


def _limpar(texto: str) -> str:
    """O modelo usa hífens e espaços especiais, que atrapalham a busca no painel."""
    return texto.translate({0x2010: "-", 0x2011: "-", 0xA0: " ", 0x202F: " "}).strip()


def ler_resposta(resposta: dict, lote: list[dict], agora: datetime) -> int:
    """Grava em cada notícia o que voltou válido e devolve quantas foram. O resto fica para a próxima."""
    escolha = resposta["choices"][0]
    if escolha.get("finish_reason") == "length":
        raise ValueError("resposta cortada pelo limite de tokens")
    feitas = set()
    for r in json.loads(escolha["message"]["content"])["noticias"]:
        i, tema, local = r["n"], taxonomia.TEMA_DO_ROTULO.get(r["tema"]), r["local"]
        if i in feitas or not 0 <= i < len(lote) or tema is None or local not in taxonomia.LOCAIS:
            continue
        lote[i]["llm"] = {
            "theme": tema,
            "state": local,
            "summary": _limpar(r["resumo"]) if tem_trecho(lote[i]) else "",
            "model": MODELO,
            "prompt": PROMPT,
            "taxonomy": taxonomia.VERSAO,
            "at": agora.isoformat(timespec="seconds"),
        }
        feitas.add(i)
    return len(feitas)


def _registrar(registro: Path, dados: dict) -> None:
    registro.parent.mkdir(parents=True, exist_ok=True)
    with registro.open("a", encoding="utf-8", newline="\n") as arq:
        arq.write(json.dumps(dados, ensure_ascii=False) + "\n")


def ler_amostra() -> dict:
    """{id: parte} da amostra de avaliação."""
    if not AMOSTRA.exists():
        return {}
    linhas = (json.loads(linha) for linha in AMOSTRA.read_text(encoding="utf-8").splitlines() if linha.strip())
    return {n["id"]: n.get("split") for n in linhas}


def pendente(n: dict, amostra: dict) -> bool:
    """Prompt novo só refaz a amostra, para ser medido. Lista de temas nova refaz o que ela afeta (taxonomia.AFETADAS)."""
    feito = n.get("llm", {})
    if n["id"] in amostra and feito.get("prompt") != PROMPT:
        return True
    return feito.get("taxonomy") != taxonomia.VERSAO and taxonomia.afetada(n, feito.get("taxonomy"))


def ordenar_pendentes(base: dict) -> list[dict]:
    """Amostra primeiro (ajuste, depois teste), depois as nunca classificadas, depois as de lista antiga; em cada grupo, as mais novas antes."""
    amostra = ler_amostra()
    ordem = {"ajuste": 0, "teste": 1}
    novas_antes = sorted((n for n in base.values() if pendente(n, amostra)), key=lambda n: n["publishedAt"], reverse=True)
    return sorted(novas_antes, key=lambda n: (n["id"] not in amostra, ordem.get(amostra.get(n["id"]), 2), "llm" in n))


def lotes_disponiveis(registro: Path, agora: datetime) -> int:
    """Quantas chamadas ainda cabem nesta execução, pelo que foi registrado nas últimas 24 horas."""
    if not registro.exists():
        return LOTES_POR_EXECUCAO
    linhas = (json.loads(linha) for linha in registro.read_text(encoding="utf-8").splitlines() if linha.strip())
    usados = sum((c.get("tokensIn") or 0) + (c.get("tokensOut") or 0) for c in linhas
                 if agora - datetime.fromisoformat(c["at"]) < timedelta(days=1))
    return max(0, min(LOTES_POR_EXECUCAO, (TOKENS_DA_COLETA_POR_DIA - usados) // TOKENS_POR_LOTE))


def classificar(base: dict, agora: datetime, salvar=lambda: None, registro: Path = REGISTRO) -> int:
    """Classifica as pendentes (altera a base no lugar). salvar() é chamado depois de cada lote."""
    chave = ler_chave()
    if not chave:
        print("LLM: sem GROQ_API_KEY, etapa pulada.")
        return 0
    pendentes = ordenar_pendentes(base)[:POR_LOTE * lotes_disponiveis(registro, agora)]
    total = 0
    for inicio in range(0, len(pendentes), POR_LOTE):
        lote = pendentes[inicio:inicio + POR_LOTE]
        linha = {"at": agora.isoformat(timespec="seconds"), "model": MODELO, "prompt": PROMPT, "items": len(lote)}
        comeco, uso = time.monotonic(), {}
        try:
            resposta = chamar(montar_pedido(lote), chave)
            uso = resposta.get("usage") or {}
            feitas = ler_resposta(resposta, lote, agora)
            total += feitas
            linha.update(ok=True, done=feitas)
        except (LimiteAtingido, ChaveInvalida) as erro:
            print(f"LLM: interrompido, {erro}")
            _registrar(registro, {**linha, "ok": False, "error": str(erro)})
            break
        except (ValueError, KeyError, TypeError, IndexError, OSError) as erro:
            print(f"LLM: lote ignorado ({erro})")
            linha.update(ok=False, error=f"{type(erro).__name__}: {erro}"[:300])
        # groqTime é o tempo de processamento na Groq; seconds inclui rede e espera por cota.
        linha.update(seconds=round(time.monotonic() - comeco, 2), groqTime=uso.get("total_time"),
                     tokensIn=uso.get("prompt_tokens"), tokensOut=uso.get("completion_tokens"))
        _registrar(registro, linha)
        salvar()
        if inicio + POR_LOTE < len(pendentes):
            time.sleep(60 * (uso.get("total_tokens") or 0) / TOKENS_POR_MINUTO)
    restantes = len(ordenar_pendentes(base))
    print(f"LLM: {total} notícias classificadas, {restantes} pendentes.")
    return total

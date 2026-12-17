"""
Identidade, deduplicação e armazenamento das notícias.

- dados/historico/AAAA-MM.jsonl : histórico completo, uma notícia por linha (base para a IA)
- site/dados/noticias.json      : recorte dos últimos 31 dias, lido pelo painel
"""

import hashlib
import json
import os
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from .taxonomia import RENOMEADOS, SECAO_DO_TEMA

DIAS_NO_PAINEL = 31
_RASTREIO = re.compile(r"^(utm_|fbclid$|gclid$|mc_|ref$|ref_src$|source$)", re.IGNORECASE)


def normalizar_url(url: str) -> str:
    """Mesma página, mesma chave: ignora http/https, www, rastreadores, âncora e barra final."""
    p = urlsplit(url.strip())
    host = (p.hostname or "").removeprefix("www.")
    if p.port and p.port not in (80, 443):
        host += f":{p.port}"
    consulta = urlencode(sorted((k, v) for k, v in parse_qsl(p.query) if not _RASTREIO.match(k)))
    return host + p.path.rstrip("/") + (f"?{consulta}" if consulta else "")


def gerar_id(url: str) -> str:
    """Estável entre execuções, ao contrário do hash() do Python."""
    return hashlib.sha256(normalizar_url(url).encode("utf-8")).hexdigest()[:16]


def _palavras(titulo: str) -> frozenset:
    sem_acento = unicodedata.normalize("NFKD", titulo.lower()).encode("ascii", "ignore").decode()
    return frozenset(re.findall(r"[a-z0-9]+", sem_acento))


def _numeros(palavras: frozenset) -> set:
    return {p for p in palavras if any(c.isdigit() for c in p)}


def mesma_noticia(a: frozenset, b: frozenset) -> bool:
    """Títulos quase iguais. Números diferentes (concurso 2801 x 2802) são notícias diferentes."""
    if a == b:
        return bool(a)
    if min(len(a), len(b)) < 5 or _numeros(a) != _numeros(b):
        return False
    return len(a & b) / len(a | b) >= 0.8


def juntar(historico: dict, novas: list[dict]) -> int:
    """Acrescenta as novas ao histórico (alterado no lugar) e devolve quantas entraram."""
    indice = [(datetime.fromisoformat(n["publishedAt"]), _palavras(n["title"])) for n in historico.values()]
    entraram = 0
    for nova in novas:
        antiga = historico.get(nova["id"])
        if antiga:
            # A fonte pode corrigir título e resumo; data, coleta, classificação e resumo por IA ficam como estavam.
            antiga["title"], antiga["summary"] = nova["title"], nova["summary"]
            continue
        data, palavras = datetime.fromisoformat(nova["publishedAt"]), _palavras(nova["title"])
        if any(abs(data - d) <= timedelta(days=3) and mesma_noticia(palavras, p) for d, p in indice):
            continue
        historico[nova["id"]] = nova
        indice.append((data, palavras))
        entraram += 1
    return entraram


def _gravar(caminho: Path, texto: str) -> None:
    """Grava num temporário e troca, para nunca deixar um arquivo pela metade."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_name(caminho.name + ".tmp")
    tmp.write_text(texto, encoding="utf-8", newline="\n")
    os.replace(tmp, caminho)


def carregar(pasta: Path) -> dict:
    historico = {}
    for arq in sorted(pasta.glob("*.jsonl")):
        for linha in arq.read_text(encoding="utf-8").splitlines():
            if linha.strip():
                n = json.loads(linha)
                for parte in (n, n.get("llm", {})):
                    if parte.get("theme") in RENOMEADOS:
                        parte["theme"] = RENOMEADOS[parte["theme"]]
                historico[n["id"]] = n
    return historico


def salvar(pasta: Path, historico: dict) -> None:
    por_mes = {}
    for n in historico.values():
        por_mes.setdefault(n["publishedAt"][:7], []).append(n)
    for mes, itens in por_mes.items():
        itens.sort(key=lambda n: (n["publishedAt"], n["id"]))
        texto = "".join(json.dumps(n, ensure_ascii=False) + "\n" for n in itens)
        arq = pasta / f"{mes}.jsonl"
        if not arq.exists() or arq.read_text(encoding="utf-8") != texto:
            _gravar(arq, texto)


def para_o_painel(n: dict) -> dict:
    """O que o painel mostra: o resultado do LLM, quando existe; senão, a classificação original."""
    llm = n.get("llm")
    visivel = {k: v for k, v in n.items() if k != "llm"}
    # O painel é público: mostra título, resumo próprio e link. O trecho da fonte fica só no histórico, para a IA.
    if n["source"] != "Hacker News":  # ali o texto é nosso: só a contagem de pontos
        visivel["summary"] = ""
    if not llm:
        return visivel
    visivel.update(
        theme=llm["theme"], section=SECAO_DO_TEMA[llm["theme"]], state=llm["state"],
        country="Global" if llm["state"] == "Internacional" else "Brasil",
        classifiedBy={"theme": llm["model"], "state": llm["model"]},
    )
    if llm["summary"]:
        visivel.update(summary=llm["summary"], summaryBy="llm")
    return visivel


def publicar(arquivo: Path, historico: dict, fontes: list[dict], agora: datetime) -> dict:
    corte = agora - timedelta(days=DIAS_NO_PAINEL)
    itens = [para_o_painel(n) for n in historico.values() if datetime.fromisoformat(n["publishedAt"]) >= corte]
    itens.sort(key=lambda n: (n["publishedAt"], n["id"]), reverse=True)
    dados = {"updatedAt": agora.isoformat(timespec="seconds"), "count": len(itens), "sources": fontes, "items": itens}
    _gravar(arquivo, json.dumps(dados, ensure_ascii=False, separators=(",", ":")))
    return dados

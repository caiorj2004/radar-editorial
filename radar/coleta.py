"""Baixa as fontes, converte tudo para um formato único e atualiza o histórico."""

import gzip
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from . import classificacao, fontes, historico, llm, rastreamento

RAIZ = Path(__file__).resolve().parent.parent
PASTA_HISTORICO = RAIZ / "dados" / "historico"
ARQUIVO_PAINEL = RAIZ / "site" / "dados" / "noticias.json"

BRT = timezone(timedelta(hours=-3))
IDADE_MAXIMA = timedelta(days=historico.DIAS_NO_PAINEL)
TAMANHO_RESUMO = 300
ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"
ARXIV = "{http://arxiv.org/schemas/atom}"


def baixar(url: str, tentativas: int = 2) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"RadarEditorial/1.0 (+{fontes.REPOSITORIO})"})
    for i in range(tentativas):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                bruto = resp.read()
            # O Google DeepMind às vezes manda gzip sem a coleta ter pedido (diagnóstico de 21/12).
            return gzip.decompress(bruto) if bruto[:2] == b"\x1f\x8b" else bruto
        except urllib.error.HTTPError as erro:
            if erro.code < 500 or i == tentativas - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if i == tentativas - 1:
                raise
        time.sleep(2)
    raise RuntimeError("inalcançável")


def limpar(texto: str | None, limite: int | None = None) -> str:
    """Tira o HTML. Com limite, corta no fim de uma palavra."""
    texto = html.unescape(re.sub(r"<[^>]+>", " ", texto or ""))
    texto = re.sub(r"\s+", " ", texto).strip()
    if limite and len(texto) > limite:
        texto = texto[:limite].rsplit(" ", 1)[0].rstrip(" ,;:.-") + "…"
    return texto


def ler_data(texto: str | None) -> datetime | None:
    """Aceita RSS (RFC 822) e ISO 8601. Sem fuso informado, considera UTC, como manda o RSS."""
    if not (texto or "").strip():
        return None
    try:
        data = parsedate_to_datetime(texto.strip())
    except (TypeError, ValueError):
        try:
            data = datetime.fromisoformat(texto.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return data if data.tzinfo else data.replace(tzinfo=timezone.utc)


def montar(*, titulo, resumo, url, data, agora, fonte, secao, tema, pais, local,
           tema_padrao="sociedade", tema_por="fonte", chave=None) -> dict | None:
    """
    Formato único de uma notícia. Devolve None se faltar o essencial ou se for antiga demais.
    chave: identidade da notícia, quando a mesma página pode render mais de uma.
    tema=None: as palavras-chave decidem, e tema_padrao vale quando nenhuma aparece.
    """
    url = (url or "").strip()
    if not titulo or not url.startswith(("http://", "https://")):
        return None
    # Sem data (ou com data no futuro), usa o início do dia da coleta e marca como estimada.
    # Início do dia, para não passar na frente das notícias que têm hora de verdade.
    estimada = data is None or data > agora + timedelta(hours=1)
    data = agora.replace(hour=0, minute=0, second=0) if estimada else data.astimezone(BRT)
    if agora - data > IDADE_MAXIMA:
        return None
    if tema is None:
        tema, tema_por = classificacao.detectar_tema(titulo, resumo, tema_padrao), classificacao.VERSAO
    return {
        "id": historico.gerar_id(chave or url),
        "section": secao,
        "title": titulo,
        "summary": resumo,
        "source": fonte,
        "publishedAt": data.isoformat(timespec="seconds"),
        "dateEstimated": estimada,
        "collectedAt": agora.isoformat(timespec="seconds"),
        "theme": tema,
        "country": pais,
        "state": classificacao.detectar_uf(titulo, resumo, local) if pais == "Brasil" else local,
        # Quem decidiu cada campo: a própria fonte (ex.: editoria) ou um classificador, com a versão.
        "classifiedBy": {"theme": tema_por, "state": classificacao.VERSAO if pais == "Brasil" else "fonte"},
        "url": url,
    }


def ler_feed(bruto: bytes, cfg: dict, agora: datetime) -> list[dict]:
    """Os itens mais novos do feed, até o limite da fonte."""
    # Caracteres de controle quebram o XML (a FAPESP publicou um \x03 em 21/12) e não fazem falta no texto.
    raiz = ET.fromstring(re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", bruto))
    entradas = raiz.findall(".//item") or raiz.findall(f".//{ATOM}entry")
    itens = []
    for e in entradas:
        if (e.findtext(f"{ARXIV}announce_type") or "").startswith("replace"):
            continue  # nova versão de artigo antigo do arXiv
        categorias = {(c.text or "").strip() for c in e.findall("category")}
        if "sponsored" in categorias or cfg.get("categorias") and not cfg["categorias"] & categorias:
            continue  # publicidade, ou categoria que não interessa desta fonte
        link = e.findtext("link") or ""
        if not link:
            el = e.find(f"{ATOM}link")
            link = el.get("href", "") if el is not None else ""
        # O G1 traz um subtítulo, melhor que o começo da matéria.
        resumo = (e.findtext("subtitle") or e.findtext("description")
                  or e.findtext(f"{ATOM}summary") or "")
        resumo = re.sub(r"^\s*arXiv:\S+ Announce Type: \S+\s*Abstract:\s*", "", resumo)
        titulo = limpar(e.findtext("title") or e.findtext(f"{ATOM}title"))
        resumo = limpar(resumo, TAMANHO_RESUMO)
        secao, tema, tema_por = cfg["secao"], cfg["tema"], "fonte"
        if cfg.get("tema_se_dados") and classificacao.fala_de_dados(f"{titulo} {resumo}"):
            secao, tema, tema_por = "dados_ia", cfg["tema_se_dados"], classificacao.VERSAO
        data = ler_data(e.findtext("pubDate") or e.findtext(f"{DC}date")
                        or e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated"))
        item = montar(titulo=titulo, resumo=resumo, url=link, data=data, agora=agora, fonte=cfg["fonte"],
                      secao=secao, tema=tema, tema_por=tema_por, pais=cfg["pais"], local=cfg["local"])
        if item:
            itens.append(item)
    # Alguns feeds (OpenAI, TI Inside) não vêm do mais novo para o mais velho: o limite vale depois de ordenar.
    return sorted(itens, key=lambda n: n["publishedAt"], reverse=True)[:cfg["limite"]]


def ler_ibge(bruto: bytes, agora: datetime) -> list[dict]:
    itens = []
    for n in json.loads(bruto).get("items", []):
        try:
            data = datetime.strptime(n.get("data_publicacao", ""), "%d/%m/%Y %H:%M:%S").replace(tzinfo=BRT)
        except ValueError:
            data = None
        titulo, resumo = limpar(n.get("titulo")), limpar(n.get("introducao"), TAMANHO_RESUMO)
        itens.append(montar(titulo=titulo, resumo=resumo, url=n.get("link"), data=data, agora=agora,
                            fonte="IBGE Notícias", secao="geral", pais="Brasil", local="Nacional",
                            tema=None, tema_padrao="economia"))
    return [i for i in itens if i]


def ler_hacker_news(bruto: bytes, agora: datetime, cfg: dict = fontes.HACKER_NEWS) -> list[dict]:
    itens = []
    for h in json.loads(bruto).get("hits", []):
        discussao = f"https://news.ycombinator.com/item?id={h.get('objectID')}"
        itens.append(montar(
            titulo=(h.get("title") or "").strip(),
            resumo=f"Em discussão no Hacker News ({h.get('points') or 0} pontos, {h.get('num_comments') or 0} comentários).",
            url=h.get("url") or discussao, data=ler_data(h.get("created_at")), agora=agora, fonte="Hacker News",
            secao=cfg["secao"], tema=cfg["tema"], pais="Global", local="Internacional"))
    return [i for i in itens if i]


def coletar_hacker_news(agora: datetime, cfg: dict = fontes.HACKER_NEWS) -> list[dict]:
    itens = []
    desde = int((agora - timedelta(days=cfg["dias"])).timestamp())
    for termo in cfg["termos"]:
        consulta = urllib.parse.urlencode({
            "query": f'"{termo}"', "tags": "story", "hitsPerPage": cfg["por_termo"],
            "restrictSearchableAttributes": "title", "typoTolerance": "false", "advancedSyntax": "true",
            "numericFilters": f"points>={cfg['pontos_minimos']},created_at_i>{desde}",
        })
        itens += ler_hacker_news(baixar(f"https://hn.algolia.com/api/v1/search_by_date?{consulta}"), agora, cfg)
    return itens


def ler_catalogo(bruto: bytes, agora: datetime, cfg: dict = fontes.CATALOGO) -> list[dict]:
    """Projetos de recompilação, decompilação e mods com versão nova. Os de mais estrelas primeiro."""
    dados, itens = json.loads(bruto), []
    projetos = {p["id"]: p for p in [*dados.get("games", []), *dados.get("mods", [])]}.values()
    for p in sorted(projetos, key=lambda p: -(p.get("stars") or 0)):
        tipo, data, descricao = cfg["tipos"].get(p.get("type")), ler_data(p.get("release_date")), limpar(p.get("description"), 180)
        versao, estreia = limpar(p.get("release"), 40), p.get("releases") == 1
        minimo = cfg["estrelas_estreia"] if estreia or p.get("type") == "mod" else cfg["estrelas"]
        if (not tipo or not data or not timedelta(0) <= agora - data <= timedelta(days=cfg["dias"])
                or (p.get("stars") or 0) < minimo or "emulator" in descricao.lower()
                # Versões automáticas, refeitas a cada mudança no código, não são lançamento.
                or re.match(r"(continuous|latest|nightly|weekly|digest)", versao, re.IGNORECASE)):
            continue
        origem = f"Junta {p['guest']} e {p['host']}" if p.get("guest") and p.get("host") else f"Plataforma de origem: {p.get('platform') or 'não informada'}"
        pagina = f"https://github.com/{p['repo']}/releases" if p.get("repo") else p.get("url")
        # A descrição e o número da versão podem mudar na página; título e data ficam os da primeira vez no mês.
        itens.append(montar(
            # "Recebe a versão" e não "lançado": o agente lia "nova versão" como estreia do projeto.
            titulo=f"{limpar(p.get('title'))}: {tipo} {'publica a primeira versão' if estreia else 'recebe a versão'} {versao}",
            resumo=f"{descricao.rstrip('.')}{'' if descricao.endswith('…') else '.'} {limpar(origem)}. Versão {versao}{', a única publicada até agora' if estreia else ''}.".lstrip(". "),
            url=pagina, chave=f"{pagina}?mes={data.astimezone(BRT):%Y-%m}", data=data, agora=agora, fonte=cfg["fonte"],
            secao=cfg["secao"], tema=cfg["tema"], pais="Global", local="Internacional"))
        if len(itens) >= cfg["limite"]:
            break
    return [i for i in itens if i]


def coletar(pasta: Path = PASTA_HISTORICO, arquivo: Path = ARQUIVO_PAINEL) -> dict:
    """Uma fonte fora do ar não derruba as outras, e o histórico nunca é apagado."""
    agora = datetime.now(BRT)
    tarefas = [(cfg["nome"], lambda c=cfg: ler_feed(baixar(c["url"]), c, agora)) for cfg in fontes.FEEDS]
    tarefas.append((fontes.IBGE["nome"], lambda: ler_ibge(baixar(fontes.IBGE["url"]), agora)))
    tarefas.append((fontes.HACKER_NEWS["nome"], lambda: coletar_hacker_news(agora)))
    tarefas.append((fontes.HACKER_NEWS_JOGOS["nome"], lambda: coletar_hacker_news(agora, fontes.HACKER_NEWS_JOGOS)))
    tarefas.append((fontes.CATALOGO["nome"], lambda: ler_catalogo(baixar(fontes.CATALOGO["url"]), agora)))

    recebidas, situacao = [], []
    for nome, tarefa in tarefas:
        try:
            itens = tarefa()
            recebidas += itens
            situacao.append({"name": nome, "ok": True, "count": len(itens)})
            print(f"  {nome}: {len(itens)}")
        except Exception as erro:  # rede, XML ou JSON inválido: registra e segue
            situacao.append({"name": nome, "ok": False, "count": 0, "error": f"{type(erro).__name__}: {erro}"[:200]})
            print(f"  {nome}: FALHOU ({erro})")
    if not any(s["ok"] for s in situacao):
        raise RuntimeError("Nenhuma fonte respondeu. Verifique a conexão; os dados anteriores foram mantidos.")

    base = historico.carregar(pasta)
    entraram = historico.juntar(base, recebidas)
    historico.salvar(pasta, base)
    llm.classificar(base, agora, salvar=lambda: historico.salvar(pasta, base))
    dados = historico.publicar(arquivo, base, situacao, agora)
    rastreamento.gravar(base, situacao, agora, arquivo=arquivo.parent / rastreamento.ARQUIVO.name)
    print(f"Novas: {entraram}. Total: {len(base)} no histórico, {dados['count']} no painel.")
    return dados

"""
Agente "pergunte às notícias": decide o que consultar (histórico de notícias e cotações), responde com fontes e, se faltar, busca de novo.

As respostas passam por três conferências em código, sem depender do modelo:
- frase que cita notícia inexistente perde essa fonte;
- frase sem nenhuma fonte só fica se for um aviso do que não foi encontrado;
- frase com número que não está nas notícias citadas é descartada.
"""

import hashlib
import json
import re
from datetime import datetime, timedelta

from . import coleta, cotacoes, juiz, llm, taxonomia

# Modelos diferentes do que classifica a coleta: na Groq, cada um tem a própria cota. O segundo é reserva.
MODELOS = ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
PROMPT_BUSCAS, PROMPT_RESPOSTA = "agente-buscas-v2", "agente-resposta-v2"
POR_BUSCA, MAXIMO_DE_NOTICIAS, POR_FONTE = 10, 12, 3
TAMANHO_PERGUNTA = 300
SEM_RESPOSTA = "Não encontrei isso nas notícias dos últimos 31 dias que o Radar acompanha."


def _prompt(nome: str, hoje: datetime) -> str:
    texto = (llm.RAIZ / "prompts" / f"{nome}.md").read_text(encoding="utf-8")
    return texto.replace("{hoje}", hoje.strftime("%d/%m/%Y"))


def versao() -> str:
    """Muda quando mudam os prompts, os modelos ou os limites: respostas avaliadas antes deixam de valer."""
    partes = [_prompt(p, datetime(2026, 1, 1)) for p in (PROMPT_BUSCAS, PROMPT_RESPOSTA)]
    partes.append(str((MODELOS, POR_BUSCA, MAXIMO_DE_NOTICIAS, POR_FONTE)))
    return hashlib.sha256("\n".join(partes).encode("utf-8")).hexdigest()[:12]


def _objeto(campos: dict) -> dict:
    return {"type": "object", "properties": campos, "required": list(campos), "additionalProperties": False}


ESQUEMA_BUSCAS = _objeto({"cotacoes": {"type": "array", "items": {"type": "string", "enum": list(cotacoes.FONTES)}}, "buscas": {"type": "array", "items": _objeto({
    "consulta": {"type": "string"},
    "secao": {"type": "string", "enum": ["", *taxonomia.TEMAS]},
    "local": {"type": "string", "enum": ["", *taxonomia.LOCAIS]},
    "dias": {"type": "integer"},
    "ordem": {"type": "string", "enum": ["relevancia", "recentes"]},
})}})
ESQUEMA_RESPOSTA = _objeto({
    "respondeu": {"type": "boolean"},
    "frases": {"type": "array", "items": _objeto({
        "texto": {"type": "string"}, "fontes": {"type": "array", "items": {"type": "integer"}}})},
    "outra_busca": {"type": "string"},
})


def _pedir(sistema: str, usuario: str, nome: str, esquema: dict, chave: str, espera: int, uso: dict, modelos: list) -> dict:
    """Pergunta ao primeiro modelo com cota. Levanta LimiteAtingido se nenhum tiver."""
    ultimo = None
    for modelo in modelos:
        pedido = {
            "model": modelo, "temperature": 0, "max_completion_tokens": 1500,  # a Groq reserva esse total na cota por minuto
            "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
            "response_format": {"type": "json_schema", "json_schema": {"name": nome, "strict": True, "schema": esquema}},
        }
        if modelo.startswith("openai/"):
            pedido["reasoning_effort"] = "low"
        try:
            resposta = llm.chamar(pedido, chave, espera)
            dados = json.loads(resposta["choices"][0]["message"]["content"])
        except (llm.LimiteAtingido, ValueError, KeyError, IndexError, TypeError) as erro:
            ultimo = erro
            continue
        uso["tokens"] = uso.get("tokens", 0) + ((resposta.get("usage") or {}).get("total_tokens") or 0)
        uso["chamadas"] = uso.get("chamadas", 0) + 1
        uso["modelo"] = modelo
        return dados
    raise llm.LimiteAtingido(str(ultimo))


def _campos(n: dict) -> tuple[str, str]:
    """(seção, local) atuais da notícia: os do LLM, quando existem."""
    feito = n.get("llm")
    if feito:
        return taxonomia.SECAO_DO_TEMA[feito["theme"]], feito["state"]
    return n["section"], n["state"]


def sem_filtros(consulta: str) -> dict:
    return {"consulta": consulta, "secao": "", "local": "", "dias": 31, "ordem": "relevancia"}


def consultar(indice, b: dict, hoje: datetime) -> list[dict]:
    """Executa uma busca planejada. Se o filtro de local deixar quase nada, busca também sem ele."""
    desde = hoje - timedelta(days=min(31, max(1, b["dias"])))

    def filtrar(n, com_local):
        if not desde <= datetime.fromisoformat(n["publishedAt"]) <= hoje + timedelta(hours=1):
            return False
        secao, local_n = _campos(n)
        if b["secao"] and secao != b["secao"]:
            return False
        return not com_local or not b["local"] or local_n == b["local"]

    achadas = []
    for com_local in (True, False):
        if len(achadas) >= 3:
            break

        def filtro(n, com_local=com_local):
            return filtrar(n, com_local)
        if b["consulta"].strip():
            lista = indice.buscar(b["consulta"], 30, "hibrida", filtro)
            if b["ordem"] == "recentes":
                # Entre as que têm a ver com o assunto, as mais novas primeiro.
                lista = sorted(lista[:12], key=lambda n: n["publishedAt"], reverse=True)
        else:
            lista = sorted(filter(filtro, indice.noticias), key=lambda n: n["publishedAt"], reverse=True)
        achadas += [n for n in lista if n not in achadas]
    # Poucas por fonte, senão os artigos do arXiv ou uma editoria ocupam tudo.
    por_fonte, saida = {}, []
    for n in achadas:
        fonte = n["source"].split(" (")[0]  # arXiv (cs.LG) e arXiv (stat.ML) contam juntos
        if b["ordem"] == "recentes" and por_fonte.get(fonte, 0) >= POR_FONTE:
            continue
        por_fonte[fonte] = por_fonte.get(fonte, 0) + 1
        saida.append(n)
    return saida[:POR_BUSCA]


def intercalar(listas: list[list[dict]], ja: list[dict]) -> list[dict]:
    """Uma de cada busca por vez, sem repetir, até o máximo e sem deixar uma fonte dominar."""
    saida, vistos, por_fonte = list(ja), {n["id"] for n in ja}, {}
    for posicao in range(POR_BUSCA):
        for lista in listas:
            if posicao >= len(lista) or len(saida) >= MAXIMO_DE_NOTICIAS + len(ja):
                continue
            n = lista[posicao]
            fonte = n["source"].split(" (")[0]
            if n["id"] in vistos or por_fonte.get(fonte, 0) >= POR_FONTE:
                continue
            vistos.add(n["id"])
            por_fonte[fonte] = por_fonte.get(fonte, 0) + 1
            saida.append(n)
    return saida


def texto_da_fonte(n: dict) -> str:
    data = datetime.fromisoformat(n["publishedAt"]).strftime("%d/%m/%Y")
    # O trecho original vem antes do resumo da IA: assim um erro do resumo não passa para a resposta.
    resumo = (n["summary"] if n["source"] != "Hacker News" else "") or (n.get("llm") or {}).get("summary", "")
    return f"{n['title']} ({n['source']}, {data}). {resumo}".strip()


def conferir(frases: list[dict], noticias: list[dict]) -> tuple[list[dict], int]:
    """(frases aprovadas, quantas foram descartadas)"""
    boas, descartadas = [], 0
    for f in frases:
        texto = re.sub(r"\s*\[\d+(?:,\s*\d+)*\]", "", f["texto"]).strip()
        fontes = [i for i in dict.fromkeys(f["fontes"]) if 1 <= i <= len(noticias)]
        if not texto:
            continue
        if not fontes:
            aviso = re.search(r"\b(não|nenhum\w*|sem)\b", texto, re.IGNORECASE) and not re.search(r"\d", texto)
            if not aviso:
                descartadas += 1
                continue
        citado = " ".join(texto_da_fonte(noticias[i - 1]) for i in fontes)
        if juiz._numeros(texto) - juiz._numeros(citado) - juiz._numeros(citado.replace("/", " ")):
            descartadas += 1
            continue
        boas.append({"texto": texto, "fontes": fontes})
    return boas, descartadas


def perguntar(pergunta: str, indice, chave: str, hoje: datetime | None = None, espera: int = 15, modelos=None) -> dict:
    """{"respondeu", "frases": [{"texto", "fontes"}], "noticias": [...], "buscas", "descartadas", "uso"}"""
    hoje = hoje or datetime.now(coleta.BRT)
    pergunta = " ".join(pergunta.split())[:TAMANHO_PERGUNTA]
    uso, modelos = {}, modelos or MODELOS
    plano = _pedir(_prompt(PROMPT_BUSCAS, hoje), pergunta, "buscas", ESQUEMA_BUSCAS, chave, espera, uso, modelos)
    valores = cotacoes.consultar(plano["cotacoes"])
    buscas = plano["buscas"][:3]
    if buscas or not valores:
        # A própria pergunta, sem filtros, sempre entra: garante o acerto já medido da busca quando o plano filtra demais.
        buscas = [sem_filtros(pergunta), *buscas]
    noticias = intercalar([consultar(indice, b, hoje) for b in buscas], valores)
    resposta = {"respondeu": False, "frases": [], "outra_busca": ""}
    for rodada in range(2):
        if noticias:
            material = {"pergunta": pergunta,
                        "noticias": [{"n": i, "texto": texto_da_fonte(n)} for i, n in enumerate(noticias, 1)]}
            resposta = _pedir(_prompt(PROMPT_RESPOSTA, hoje), json.dumps(material, ensure_ascii=False), "resposta",
                              ESQUEMA_RESPOSTA, chave, espera, uso, modelos)
        outra = resposta["outra_busca"].strip()
        if resposta["respondeu"] or rodada or not outra:
            break
        nova = sem_filtros(outra)
        mais = intercalar([consultar(indice, nova, hoje)], noticias)
        if len(mais) == len(noticias):
            break
        buscas, noticias = buscas + [nova], mais
    frases, descartadas = conferir(resposta["frases"], noticias)
    respondeu = resposta["respondeu"] and any(f["fontes"] for f in frases)
    return {"respondeu": respondeu, "frases": frases if respondeu else [], "noticias": noticias, "buscas": buscas,
            "descartadas": descartadas, "uso": uso}


def formatar(r: dict) -> str:
    """Resposta em Markdown, com as fontes renumeradas na ordem em que aparecem."""
    if not r["respondeu"]:
        return SEM_RESPOSTA
    ordem = list(dict.fromkeys(i for f in r["frases"] for i in f["fontes"]))
    novo = {antigo: k for k, antigo in enumerate(ordem, 1)}

    def limpo(t):  # títulos vêm de fora: não podem virar link nem HTML
        return re.sub(r"([\\\[\]<>*_`])", r"\\\1", t)

    linhas = [limpo(f["texto"]) + "".join(f" [{novo[i]}]" for i in f["fontes"]) for f in r["frases"]]
    L = ["\n\n".join(linhas), "", "**Fontes**", ""]
    for antigo, k in novo.items():
        n = r["noticias"][antigo - 1]
        data = datetime.fromisoformat(n["publishedAt"]).strftime("%d/%m/%Y")
        url = n["url"].replace("(", "%28").replace(")", "%29").replace(" ", "%20")
        L.append(f"{k}. [{limpo(n['title'])}]({url}) · {n['source']}, {data}")
    return "\n".join(L)

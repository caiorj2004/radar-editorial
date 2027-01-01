"""
Agente "pergunte às notícias": decide o que consultar (histórico de notícias e cotações), responde com fontes e, se faltar, busca de novo.

Um dicionário de termos (agente/dicionario.jsonl) liga o jeito de perguntar às palavras das notícias.

As respostas passam por três conferências em código, sem depender do modelo:
- frase que cita notícia inexistente perde essa fonte;
- frase sem nenhuma fonte só fica se for um aviso do que não foi encontrado;
- frase com número que não está nas notícias citadas é descartada.
Depois, outro modelo compara cada frase com as notícias citadas e corrige ou corta o que não confere.
"""

import hashlib
import json
import re
from datetime import datetime, timedelta

from . import bedrock, busca, coleta, cotacoes, dicionario, juiz, llm, taxonomia

# Modelos diferentes do que classifica a coleta: na Groq, cada um tem a própria cota. O segundo é reserva.
PROMPT_BUSCAS, PROMPT_RESPOSTA = "agente-buscas-v3", "agente-resposta-v7"
# O revisor é maior que o redator e não é o juiz da avaliação (Qwen), para a medida não ser feita por quem corrigiu.
# A cota dele é dividida com a coleta, que usa até 130 mil dos 200 mil tokens do dia.
ESFORCO_REVISOR = "low"  # com "medium", a Groq recusou o JSON do revisor (teste de 21/12)
NOVA_PRO = "bedrock/us.amazon.nova-pro-v1:0"
# Redator e planejador. Nova Pro desde 29/12: na comparação sem revisor (12 perguntas reais, 2 rodadas), o juiz apontou
# 2 de 10 respostas nas duas rodadas, contra 5 de 11 e 4 de 10 do gpt-oss-20b. Sem credenciais da AWS, segue o 20b.
MODELOS = [NOVA_PRO, "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
# O Nova Pro prefere não responder: em 30 e 31/12 disse "não sei" em 4 a 6 perguntas de fato cuja notícia a busca
# tinha trazido, e a regra do prompt v7 não mudou isso. Quando ele não responde, o gpt-oss-20b tenta com as mesmas
# notícias (ele acertou 30 de 32 fatos e 6 de 6 "não sei" no v6); a resposta dele passa pelas mesmas conferências.
SEGUNDO_REDATOR = "openai/gpt-oss-20b"
REVISORES, PROMPT_REVISAO = ["openai/gpt-oss-120b", NOVA_PRO, "qwen/qwen3.8-27b"], "agente-revisao-v4"
# O Nova Pro é reserva, quando a Groq recusa. Como segunda opinião, não pegou nenhum erro a mais nas frases de
# validação (22/12: 120b 5 de 9, Nova 0 de 9, os dois 5 de 9) e quase dobrava os tokens por pergunta.
# Com um nome aqui, a frase é corrigida se qualquer um dos dois revisores apontar problema.
SEGUNDO_REVISOR = None
POR_BUSCA, MAXIMO_DE_NOTICIAS, POR_FONTE = 10, 12, 3
TAMANHO_PERGUNTA = 300
SEM_RESPOSTA = "Não encontrei isso nas notícias dos últimos 31 dias que o Radar acompanha."


def _prompt(nome: str, hoje: datetime) -> str:
    texto = (llm.RAIZ / "prompts" / f"{nome}.md").read_text(encoding="utf-8")
    return texto.replace("{hoje}", hoje.strftime("%d/%m/%Y"))


def versao() -> str:
    """Muda quando mudam os prompts, os modelos ou os limites: respostas avaliadas antes deixam de valer."""
    partes = [_prompt(p, datetime(2026, 1, 1)) for p in (PROMPT_BUSCAS, PROMPT_RESPOSTA, PROMPT_REVISAO)]
    partes.append(dicionario.ARQUIVO.read_text(encoding="utf-8"))
    partes.append(str((MODELOS, SEGUNDO_REDATOR, REVISORES, SEGUNDO_REVISOR, ESFORCO_REVISOR, POR_BUSCA, MAXIMO_DE_NOTICIAS, POR_FONTE)))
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
ESQUEMA_REVISAO = _objeto({"itens": {"type": "array", "items": _objeto({
    "n": {"type": "integer"}, "quem": {"type": "string"}, "quando": {"type": "string"}, "certeza": {"type": "string"},
    "acrescimo": {"type": "string"}, "tipo": {"type": "string", "enum": juiz.TIPOS}, "problema": {"type": "string"},
    "corrigida": {"type": "string"}})}})


def _pedir(sistema: str, usuario: str, nome: str, esquema: dict, chave: str, espera: int, uso: dict, modelos: list,
           esforco: str = "low") -> dict:
    """Pergunta ao primeiro modelo com cota. Levanta LimiteAtingido se nenhum tiver."""
    ultimo = None
    for modelo in modelos:
        if modelo.startswith(bedrock.PREFIXO):
            try:
                dados, tokens = bedrock.pedir(modelo, sistema, usuario, nome, esquema)
            except (bedrock.SemAcesso, llm.LimiteAtingido, ValueError, KeyError, TypeError) as erro:
                ultimo = erro
                continue
            uso["tokens"] = uso.get("tokens", 0) + tokens
            uso["usd"] = round(uso.get("usd", 0) + bedrock.ULTIMO["usd"], 6)
            uso["chamadas"] = uso.get("chamadas", 0) + 1
            uso["modelo"] = modelo
            return dados
        pedido = {
            "model": modelo, "temperature": 0, "max_completion_tokens": 1500,  # a Groq reserva esse total na cota por minuto
            "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
            "response_format": {"type": "json_schema", "json_schema": {"name": nome, "strict": True, "schema": esquema}},
        }
        if modelo.startswith("openai/"):
            pedido["reasoning_effort"] = esforco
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


GENERICAS = set(busca.termos("""últimas últimos notícia notícias principais importante importantes grande grandes impacto recente recentes
novidade novidades manchete manchetes destaque destaques hoje agora semana dia dias mês brasil brasileira brasileiras nacional nacionais mundo
mundiais mundial internacional internacionais gerais geral aconteceu acontecendo acontece houve rolou rolando"""))


def sem_assunto(consulta: str) -> bool:
    """ "Últimas notícias de impacto no Brasil" não diz o assunto: procurar a palavra "impacto" só atrapalha."""
    return not set(busca.termos(consulta)) - GENERICAS


def manchetes(pergunta: str) -> dict:
    mundo, brasil = (re.search(p, pergunta, re.IGNORECASE) for p in (r"\bmundo|\bmundia|\binternaciona", r"\bbrasil|\bnaciona"))
    local = "" if bool(mundo) == bool(brasil) else "Internacional" if mundo else "Nacional"
    return {"consulta": "", "secao": "geral", "local": local, "dias": 7, "ordem": "recentes"}


def planejar(pergunta: str, buscas: list[dict], verbetes: list[dict], indice, hoje: datetime) -> tuple[list[dict], list[list[dict]]]:
    """(buscas que valem, resultado de cada uma). Junta ao plano do modelo o dicionário e o que o código garante."""
    if sem_assunto(pergunta):
        dias = min([7, *(b["dias"] for b in buscas)])
        buscas = [{**manchetes(pergunta), "dias": max(2, dias)}]
        return buscas, [consultar(indice, buscas[0], hoje)]
    ampla = any(b["ordem"] == "recentes" for b in buscas)
    if not verbetes or not ampla:
        # A própria pergunta, sem filtros: garante o acerto já medido da busca quando o plano filtra demais.
        buscas = [sem_filtros(pergunta), *buscas]
    buscas = [b for i, b in enumerate(buscas) if b not in buscas[:i]]
    if not verbetes:
        return buscas, [consultar(indice, b, hoje) for b in buscas]
    desde = hoje - timedelta(days=31)
    base = [n for n in indice.noticias if desde <= datetime.fromisoformat(n["publishedAt"]) <= hoje + timedelta(hours=1)]
    if ampla:
        base.sort(key=lambda n: n["publishedAt"], reverse=True)
    else:  # pergunta sobre um fato: no empate, a mais parecida com a pergunta
        ids = {n["id"] for n in base}
        metodo = "palavras" if indice.vetores is None else "significado"
        base = indice.buscar(pergunta, len(base), metodo, lambda n: n["id"] in ids)
    do_dicionario = dicionario.buscar(verbetes, base, len(base))
    so_estas = None
    if ampla and len(do_dicionario) >= 3 and all(v.get("basta") for v in verbetes):
        so_estas = {n["id"] for n in do_dicionario}
    listas = [consultar(indice, b, hoje, so_estas) for b in buscas]
    nome = ", ".join(v["termos"][0].rstrip("*") for v in verbetes)
    return ([{"consulta": f"dicionário: {nome}", "secao": "", "local": "", "dias": 31, "ordem": "relevancia"}, *buscas],
            [por_fonte(do_dicionario)[:POR_BUSCA], *listas])


def por_fonte(noticias: list[dict]) -> list[dict]:
    """No máximo POR_FONTE de cada, senão os artigos do arXiv ou uma editoria ocupam tudo."""
    conta, saida = {}, []
    for n in noticias:
        fonte = n["source"].split(" (")[0]  # arXiv (cs.LG) e arXiv (stat.ML) contam juntos
        if conta.get(fonte, 0) < POR_FONTE:
            conta[fonte] = conta.get(fonte, 0) + 1
            saida.append(n)
    return saida


def consultar(indice, b: dict, hoje: datetime, so_estas: set | None = None) -> list[dict]:
    """
    Executa uma busca planejada. Se o filtro de local deixar quase nada, busca também sem ele.
    A seção "geral" só vale sem assunto definido ("últimas notícias"): polêmica de IA ou lançamento pode estar em outra.
    """
    secao_pedida = ("" if b["secao"] == "geral" else b["secao"]) if b["consulta"].strip() else b["secao"] or "geral"
    desde = hoje - timedelta(days=min(31, max(1, b["dias"])))

    def filtrar(n, com_local):
        if so_estas is not None and n["id"] not in so_estas:
            return False
        if not desde <= datetime.fromisoformat(n["publishedAt"]) <= hoje + timedelta(hours=1):
            return False
        secao, local_n = _campos(n)
        if secao_pedida and secao != secao_pedida:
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
            lista = indice.repercussao(filtro, 30)
        achadas += [n for n in lista if n not in achadas]
    return (por_fonte(achadas) if b["ordem"] == "recentes" and b["consulta"].strip() else achadas)[:POR_BUSCA]


def intercalar(listas: list[list[dict]], ja: list[dict]) -> list[dict]:
    """Uma de cada busca por vez, sem repetir, até o máximo e sem deixar uma fonte dominar."""
    fila, vistos = [], {n["id"] for n in ja}
    for posicao in range(POR_BUSCA):
        for lista in listas:
            if posicao < len(lista) and lista[posicao]["id"] not in vistos:
                vistos.add(lista[posicao]["id"])
                fila.append(lista[posicao])
    escolhidas = por_fonte(fila)[:MAXIMO_DE_NOTICIAS]
    # Se quase tudo vem de uma fonte só, como no noticiário do mundo, é melhor repetir a fonte do que responder com pouco.
    escolhidas += [n for n in fila if n not in escolhidas][:max(0, MAXIMO_DE_NOTICIAS * 2 // 3 - len(escolhidas))]
    return ja + escolhidas


def sem_frase_cortada(trecho: str) -> str:
    """As fontes cortam o trecho no meio da frase. O modelo tentava completar, então a frase incompleta sai."""
    trecho = re.sub(r"\s*Read more$", "", trecho.strip())
    if not re.search(r"(…|\.\.\.|\[[.…]+\])$", trecho):
        return trecho
    inteiras = re.split(r"(?<=[.!?])(?:[\"”’'])?\s+(?=[\"“‘'A-ZÀ-Ú])", trecho)[:-1]
    inteiras = " ".join(inteiras)
    if len(inteiras) >= max(60, len(trecho) / 2):
        return inteiras
    # Quando sobraria pouco, o pedaço ainda informa: fica, avisando que foi cortado.
    return re.sub(r"\s*(…|\.\.\.|\[[.…]+\])$", "", trecho) + " [texto cortado aqui]"


def texto_da_fonte(n: dict) -> str:
    data = datetime.fromisoformat(n["publishedAt"]).strftime("%d/%m/%Y")
    # O trecho original vem antes do resumo da IA: assim um erro do resumo não passa para a resposta.
    resumo = (n["summary"] if n["source"] != "Hacker News" else "") or (n.get("llm") or {}).get("summary", "")
    return f"{n['title']} ({n['source']}, {data}). {sem_frase_cortada(resumo)}".strip()


# Orações de comentário que o redator gosta de pendurar no fim da frase ("..., refletindo um clima de debate").
COMENTARIOS = ("refletindo", "reforçando", "evidenciando", "demonstrando", "sinalizando", "mostrando", "indicando",
               "levantando", "aumentando", "ampliando", "gerando", "causando", "consolidando", "intensificando",
               "alimentando", "alegando", "destacando", "marcando", "acirrando", "elevando")


def sem_comentario(texto: str, citado: str) -> str:
    """Corta a oração final de comentário quando a fonte não usa esse verbo."""
    m = re.search(r",\s+(" + "|".join(COMENTARIOS) + r")\b[^,;]*$", texto, re.IGNORECASE)
    if not m or m.group(1).lower() in citado.lower():
        return texto
    return texto[:m.start()].rstrip() + "."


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
        texto = sem_comentario(texto, citado)
        if juiz._numeros(texto) - juiz._numeros(citado) - juiz._numeros(citado.replace("/", " ")):
            descartadas += 1
            continue
        boas.append({"texto": texto, "fontes": fontes})
    return boas, descartadas


def _decisoes(itens: list[dict], chave: str, hoje: datetime, espera: int, gasto: dict, modelos: list) -> dict:
    """{n: decisão} dos itens apontados por um revisor."""
    r = _pedir(_prompt(PROMPT_REVISAO, hoje), json.dumps(itens, ensure_ascii=False), "revisao", ESQUEMA_REVISAO,
               chave, espera, gasto, modelos, ESFORCO_REVISOR)
    return {d["n"]: d for d in r["itens"] if d["tipo"] != "nenhum"}


def juntar(primeiro: dict, segundo: dict) -> dict:
    """União das decisões: vale a do primeiro revisor quando os dois apontam a mesma frase."""
    return {**segundo, **primeiro}


def revisar(frases: list[dict], noticias: list[dict], chave: str, hoje: datetime, espera: int, uso: dict,
            revisores: list, segundo: str | None = None) -> tuple[list[dict], list[dict], bool]:
    """(frases revisadas, o que mudou, se a revisão aconteceu). Sem cota para revisar, as frases ficam como estão."""
    com_fonte = [f for f in frases if f["fontes"]]
    if not com_fonte:
        return frases, [], True
    itens = [{"n": i, "frase": f["texto"], "noticias": [texto_da_fonte(noticias[k - 1]) for k in f["fontes"]],
              **({"alertas": a} if (a := alertas(f, noticias)) else {})}
             for i, f in enumerate(com_fonte)]
    gasto = {}
    try:
        decisoes = _decisoes(itens, chave, hoje, espera, gasto, revisores)
    except llm.LimiteAtingido:
        return frases, [], False
    uso["tokens_revisor"], uso["revisor"] = gasto["tokens"], gasto["modelo"]
    if segundo and segundo != gasto["modelo"] and (not segundo.startswith(bedrock.PREFIXO) or bedrock.disponivel()):
        extra = {}
        try:
            decisoes = juntar(decisoes, _decisoes(itens, chave, hoje, espera, extra, [segundo]))
            uso["tokens_revisor"] += extra["tokens"]
            uso["revisor"] += " + " + segundo
        except llm.LimiteAtingido:
            pass  # a segunda opinião é um reforço; sem ela, vale a primeira
    saida, mudancas, n = [], [], -1
    for f in frases:
        n += bool(f["fontes"])
        d = decisoes.get(n) if f["fontes"] else None
        if not d:
            saida.append(f)
            continue
        # A correção passa pelas mesmas conferências em código; se não passar, a frase sai.
        nova = conferir([{"texto": d["corrigida"], "fontes": f["fontes"]}], noticias)[0]
        saida += nova
        mudancas.append({"antes": f["texto"], "tipo": d["tipo"], "problema": d["problema"], "depois": nova[0]["texto"] if nova else ""})
    return saida, mudancas, True


def _contem(termos: set[str], termo: str) -> bool:
    """O termo, ou outra forma da mesma palavra ("recompilacoe" e "recompilacao"), está entre os termos."""
    raiz = termo[:6] if len(termo) >= 7 else termo
    return termo in termos or (len(termo) >= 7 and any(t.startswith(raiz) for t in termos))


def _raras(pergunta: str, indice, noticias: list[dict], verbetes: list[dict], ate: int,
           com_dicionario: bool = False) -> list[tuple[str, int]]:
    """(palavra, em quantas notícias da base aparece) das palavras raras da pergunta que nenhuma notícia recebida contém."""
    em_quantas = getattr(indice, "em_quantas", None)
    if em_quantas is None:
        return []
    do_dicionario = set() if com_dicionario else {t for v in verbetes for termo in v["termos"] for t in busca.termos(termo.rstrip("*"))}
    recebidas = {t for n in noticias for t in busca.termos(texto_da_fonte(n))}
    saida = []
    for palavra in re.findall(r"[\w\-.]+", pergunta):
        ts = busca.termos(palavra)
        if (len(palavra) >= 4 and ts and not any(c.isdigit() for c in palavra) and not set(ts) & (GENERICAS | do_dicionario)
                and all(em_quantas.get(t, 0) <= ate and not _contem(recebidas, t) for t in ts)
                and palavra not in [p for p, _ in saida]):
            saida.append((palavra, max(em_quantas.get(t, 0) for t in ts)))
    return saida


def sem_noticia(pergunta: str, indice, noticias: list[dict], verbetes: list[dict]) -> list[str]:
    """Palavras da pergunta (nomes, apelidos) que nenhuma notícia da base menciona.

    O redator decide se é o assunto pedido; se for, avisa que não encontrou notícia sobre ele."""
    return [p for p, n in _raras(pergunta, indice, noticias, verbetes, 2) if n == 0]


def buscar_raras(pergunta: str, indice, noticias: list[dict], verbetes: list[dict], hoje: datetime) -> list[dict]:
    """Nome pouco citado que existe na base, mas não veio nas buscas: busca por ele também, sem filtros.

    Em 25/12, as buscas da pergunta sobre o Skydive da OpenAI filtraram os últimos 7 dias e as notícias dele, mais
    antigas, ficaram de fora; o agente disse que não havia notícia. Vale também para termos do dicionário."""
    do_dicionario = {t for v in verbetes for termo in v["termos"] for t in busca.termos(termo.rstrip("*"))}
    for palavra, n in _raras(pergunta, indice, noticias, verbetes, 5, com_dicionario=True):
        # Só nomes: com maiúscula fora do começo da frase, ou do dicionário. "curiosidade" é rara na base, mas não é assunto.
        nome = palavra[:1].isupper() and not re.search(rf"(^|[.?!]\s+){re.escape(palavra)}\b", pergunta)
        if n and (nome or set(busca.termos(palavra)) & do_dicionario):
            noticias = intercalar([consultar(indice, sem_filtros(palavra), hoje)], noticias)
    return noticias


def sem_falsa_ausencia(frases: list[dict], descartadas: int, existem: list[str]) -> tuple[list[dict], int]:
    """Tira "não há notícia sobre X" quando X é um nome da pergunta que existe no histórico."""
    saida = []
    for f in frases:
        if (not f["fontes"] and re.search(r"\bnão\b.*\bnotícia", f["texto"], re.IGNORECASE)
                and any(re.search(rf"\b{re.escape(p)}\b", f["texto"], re.IGNORECASE) for p in existem)):
            descartadas += 1
            continue
        saida.append(f)
    return saida, descartadas


# ---- Garantias em código (27/12): o que o prompt pedia e o modelo seguia só às vezes. ----

MARCADOR = "[texto cortado aqui]"
RELATO_FONTE = re.compile(r"\b(reportedly|allegedly|appears? to|rumou?red|supostamente|teria[m]?|estaria[m]?|segundo relatos|segundo fontes)\b", re.I)
RELATO_FRASE = re.compile(r"\b(parece[m]?|aparentemente|teria[m]?|estaria[m]?|supostamente|segundo|de acordo com|relat|rumor|afirm|diz(em)?|disse)", re.I)
UNIDADES = r"(horas?|h|%|por cento|mil|milh(?:ão|ões)|bilh(?:ão|ões)|dias?|anos?|funcionários|empregos|vagas|pessoas)"
NUMERO = re.compile(r"(?:US\$|R\$|\$)?\s?(\d+(?:[.,]\d+)?)\s?" + UNIDADES + r"\b", re.I)


def _so_titulo(n: dict) -> bool:
    resumo = (n["summary"] if n["source"] != "Hacker News" else "") or (n.get("llm") or {}).get("summary", "")
    return not resumo.strip()


def _conteudo(texto: str) -> set[str]:
    return {t for t in busca.termos(texto) if len(t) >= 4} - GENERICAS


def alem_do_titulo(frase: str, fontes: list[dict]) -> bool:
    """Fonte só com título (Hacker News): a frase não pode dizer muito mais do que o título."""
    if not fontes or not all(_so_titulo(n) for n in fontes):
        return False
    termos, titulo = _conteudo(frase), {t for n in fontes for t in _conteudo(n["title"] + " " + n["source"])}
    return len(termos) >= 4 and len(termos & titulo) / len(termos) < 0.5


def _numeros(texto: str) -> set[tuple[str, str]]:
    def unidade(u):
        u = u.lower()
        return "hora" if u in ("h", "hora", "horas") else "%" if u in ("%", "por cento") else u.rstrip("s")
    return {(m.group(1).replace(",", "."), unidade(m.group(2))) for m in NUMERO.finditer(texto)}


def alertas(frase: dict, noticias: list[dict]) -> list[str]:
    """Avisos para o revisor, achados em código, que ele precisa resolver."""
    fontes = [noticias[i - 1] for i in frase["fontes"]]
    textos = [texto_da_fonte(n) for n in fontes]
    avisos = []
    if any(RELATO_FONTE.search(t) for t in textos) and not RELATO_FRASE.search(frase["texto"]):
        avisos.append("A fonte trata o fato como relato (reportedly, teria, segundo relatos); a frase o afirma como certo.")
    na_frase = _numeros(frase["texto"])
    for valor, unidade in na_frase:
        if unidade not in ("hora", "%", "dia"):  # valores em dinheiro e contagens mudam de notícia para notícia sem divergir
            continue
        for n in noticias:  # qualquer notícia recebida sobre o mesmo assunto
            if len(_conteudo(frase["texto"]) & _conteudo(texto_da_fonte(n))) < 2:
                continue
            outros = {v for v, u in _numeros(texto_da_fonte(n)) if u == unidade and v != valor
                      and not re.search(rf"(?<![\d.,]){re.escape(v).replace(r'\.', '[.,]')}(?![\d.,])", frase["texto"])}
            if outros:
                avisos.append(f"Outra notícia sobre o assunto traz {', '.join(sorted(outros))} {unidade} em vez de {valor}: "
                              "se for o mesmo dado, a frase deve dizer que as notícias divergem.")
                break
    return avisos


def corrompida(texto: str) -> bool:
    """Texto que saiu quebrado do modelo: "funciona com o LLMs do tipo LLMs, como o do tipo LLMs" (Nova Pro, 30/12)."""
    palavras = re.findall(r"\w+", texto.lower())
    trios = [tuple(palavras[i:i + 3]) for i in range(len(palavras) - 2)]
    repetido = any(trios.count(t) >= 3 for t in set(trios) if any(len(w) >= 3 for w in t))
    eco = re.search(r"\b(\w{3,})\s+(?:do|da|de)\s+tipo\s+\1\b", texto, re.IGNORECASE)
    return bool(repetido or eco)


def garantir(frases: list[dict], noticias: list[dict], descartadas: int) -> tuple[list[dict], int]:
    """Tira o marcador de trecho cortado e frases que vão além do título quando a fonte só tem título."""
    saida = []
    for f in frases:
        texto = f["texto"].replace(MARCADOR, "").strip()
        if texto != f["texto"].strip() and not re.search(r"[.!?]$", texto):
            descartadas += 1  # a frase terminava no marcador: o resto seria inventado
            continue
        if corrompida(texto) or alem_do_titulo(texto, [noticias[i - 1] for i in f["fontes"]]):
            descartadas += 1
            continue
        saida.append({**f, "texto": texto})
    return saida, descartadas


# Palavras que só aparecem em texto em inglês: muitas delas numa resposta indicam que o redator trocou de língua.
INGLES = re.compile(r"\b(the|and|with|which|that|was|were|has|have|its|their|from|by|after|over)\b", re.IGNORECASE)


def em_ingles(frases: list[dict]) -> bool:
    texto = " ".join(f["texto"] for f in frases)
    palavras = len(texto.split())
    return palavras >= 8 and len(INGLES.findall(texto)) / palavras > 0.08


def perguntar(pergunta: str, indice, chave: str, hoje: datetime | None = None, espera: int = 15, modelos=None, revisores=None,
              segundo: str | None = None, com_revisor: bool = True) -> dict:
    """{"respondeu", "frases": [{"texto", "fontes"}], "noticias", "buscas", "descartadas", "revisao", "revisado", "uso"}"""
    hoje = hoje or datetime.now(coleta.BRT)
    pergunta = " ".join(pergunta.split())[:TAMANHO_PERGUNTA]
    uso, modelos, verbetes = {}, modelos or MODELOS, dicionario.reconhecer(pergunta, hoje)
    termos = [f"{v['termos'][0].rstrip('*')}: {v['significado']}" for v in verbetes if v["significado"]]
    com_termos = pergunta + ("\n\nTermos:\n- " + "\n- ".join(termos) if termos else "")
    plano = _pedir(_prompt(PROMPT_BUSCAS, hoje), com_termos, "buscas", ESQUEMA_BUSCAS, chave, espera, uso, modelos)
    valores = cotacoes.consultar(plano["cotacoes"])
    buscas = plano["buscas"][:3]
    listas = []
    if buscas or not valores:
        buscas, listas = planejar(pergunta, buscas, verbetes, indice, hoje)
    noticias = buscar_raras(pergunta, indice, intercalar(listas, valores), verbetes, hoje)
    resposta = {"respondeu": False, "frases": [], "outra_busca": ""}
    for rodada in range(2):
        if noticias:
            faltam = sem_noticia(pergunta, indice, noticias, verbetes)
            material = {"pergunta": pergunta, **({"termos": termos} if termos else {}),
                        **({"sem_noticia": faltam} if faltam else {}),
                        "noticias": [{"n": i, "texto": texto_da_fonte(n)} for i, n in enumerate(noticias, 1)]}
            conteudo = json.dumps(material, ensure_ascii=False)
            resposta = _pedir(_prompt(PROMPT_RESPOSTA, hoje), conteudo, "resposta", ESQUEMA_RESPOSTA, chave, espera, uso, modelos)
            if em_ingles(resposta["frases"]):  # aconteceu em 25/12: notícias em inglês puxaram a resposta para o inglês
                resposta = _pedir(_prompt(PROMPT_RESPOSTA, hoje), conteudo + "\n\nResponda em português do Brasil, traduzindo o que vier em inglês.",
                                  "resposta", ESQUEMA_RESPOSTA, chave, espera, uso, modelos)
        outra = resposta["outra_busca"].strip()
        if resposta["respondeu"] or rodada or not outra:
            break
        nova = sem_filtros(outra)
        mais = intercalar([consultar(indice, nova, hoje)], noticias)
        if len(mais) == len(noticias):
            break
        buscas, noticias = buscas + [nova], mais
    existem = [p for p, n in _raras(pergunta, indice, [], verbetes, 5, com_dicionario=True) if n]

    def conferidas(r: dict, descartadas: int = 0) -> tuple[list[dict], int]:
        frases, descartadas = conferir(r["frases"], noticias)
        frases, descartadas = garantir(frases, noticias, descartadas)
        return sem_falsa_ausencia(frases, descartadas, existem)

    frases, descartadas = conferidas(resposta)
    if (noticias and SEGUNDO_REDATOR and SEGUNDO_REDATOR not in modelos[:1]
            and not (resposta["respondeu"] and any(f["fontes"] for f in frases))):
        try:
            outra = _pedir(_prompt(PROMPT_RESPOSTA, hoje), conteudo, "resposta", ESQUEMA_RESPOSTA, chave, espera, uso, [SEGUNDO_REDATOR])
            novas, cortadas = conferidas(outra, descartadas)
            if outra["respondeu"] and any(f["fontes"] for f in novas):
                resposta, frases, descartadas = outra, novas, cortadas
                uso["segundo_redator"] = SEGUNDO_REDATOR
        except llm.LimiteAtingido:
            pass  # sem cota para a segunda tentativa, fica o "não sei"
    mudancas, revisado = [], True
    if resposta["respondeu"] and com_revisor:
        frases, mudancas, revisado = revisar(frases, noticias, chave, hoje, espera, uso, revisores or REVISORES, segundo or SEGUNDO_REVISOR)
    respondeu = resposta["respondeu"] and any(f["fontes"] for f in frases)
    return {"respondeu": respondeu, "frases": frases if respondeu else [], "noticias": noticias, "buscas": buscas,
            "sem_noticia": sem_noticia(pergunta, indice, noticias, verbetes),
            "descartadas": descartadas, "revisao": mudancas, "revisado": revisado, "uso": uso}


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

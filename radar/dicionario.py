"""
Dicionário de termos: liga o jeito de perguntar às palavras que as notícias usam ("treta" → processo, crítica, lawsuit).

Cada linha de agente/dicionario.jsonl tem:
- "termos": como a pessoa pode escrever. Basta um deles aparecer na pergunta;
- "significado": explicação curta, que vai para o modelo entender a pergunta. Não é fonte: nunca sustenta uma frase da resposta;
- "buscar": palavras que aparecem nas notícias, em português e inglês. "*" no fim aceita continuações (demiti* → demitiu).
- "basta" (opcional): as palavras de "buscar" cobrem bem o assunto. Em pergunta ampla, notícia sem nenhuma delas fica de fora.
Siglas em maiúsculas de até 4 letras em "buscar" só casam em maiúsculas, para "AI" não casar com "ai".
"""

import json
import re
import unicodedata
from datetime import datetime

from . import llm

ARQUIVO = llm.RAIZ / "agente" / "dicionario.jsonl"


def carregar() -> list[dict]:
    return [json.loads(l) for l in ARQUIVO.read_text(encoding="utf-8").splitlines() if l.strip()]


def _simples(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()


def _padrao(termos: list[str], siglas: bool) -> re.Pattern:
    partes = []
    for t in termos:
        t = _simples(t)
        corpo = re.escape(t.rstrip("*")).replace(r"\ ", r"[\s-]+") + (r"\w*" if t.endswith("*") else "")
        partes.append(corpo if siglas and t.isupper() and len(t) <= 4 else f"(?i:{corpo})")
    return re.compile(r"\b(?:" + "|".join(partes) + r")\b")


def reconhecer(pergunta: str, hoje: datetime, verbetes: list[dict] | None = None) -> list[dict]:
    """Verbetes cujo termo aparece na pergunta. Um ano futuro junto deles também conta ("lançamentos de 2027")."""
    texto = _simples(pergunta)
    achados = [v for v in (carregar() if verbetes is None else verbetes) if _padrao(v["termos"], False).search(texto)]
    futuros = [a for a in re.findall(r"\b20\d\d\b", texto) if int(a) > hoje.year]
    return achados + [{"termos": [a], "significado": "", "buscar": [a], "basta": True} for a in futuros if achados]


def buscar(verbetes: list[dict], noticias: list[dict], quantas: int = 10) -> list[dict]:
    """
    Notícias que falam dos verbetes reconhecidos, as que os trazem no título primeiro. No empate, vale a ordem recebida.
    Se alguma junta dois verbetes ou mais (IA + polêmica), as que têm só um ficam de fora.
    """
    padroes = [_padrao(v["buscar"], True) for v in verbetes]
    pontos = []
    for n in noticias:
        titulo = _simples(n["title"])
        tudo = f"{titulo} {_simples((n.get('llm') or {}).get('summary', ''))} {_simples(n['summary'])}"
        tem = sum(bool(p.search(tudo)) for p in padroes)
        if tem:
            pontos.append((tem, sum(bool(p.search(titulo)) for p in padroes), n))
    minimo = min(2, max((x[0] for x in pontos), default=0))
    return [x[-1] for x in sorted(pontos, key=lambda x: x[:2], reverse=True) if x[0] >= minimo][:quantas]

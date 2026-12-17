"""
Aponta rótulos manuais que parecem divergir do guia, para quem rotulou conferir.

São regras tiradas do guia, aplicadas às partes de ajuste e de teste. De propósito, não usam o palpite de nenhum
modelo: rever só os casos em que o modelo discorda puxaria os rótulos na direção dele e inflaria o resultado.
"""

import re

from . import fontes

FONTES_DE_FORA = {f["fonte"] for f in fontes.FEEDS if f["pais"] == "Global" and f["fonte"] != "Agência Brasil"}
FONTES_DE_FORA.add(fontes.HACKER_NEWS["nome"])


def _re(*palavras) -> re.Pattern:
    return re.compile(rfr"(?<!\w)(?:{'|'.join(palavras)})(?!\w)", re.IGNORECASE)


# (temas em que olhar, o que procurar no título, tema que o guia indica)
REGRAS = [
    ({"Lançamentos & Atualizações"}, _re("sales?", "sold", "million players", r"\d+m players", "layoffs?", "laid off", r"acqui\w+",
                                         "revenue", "shut(?:s|ting)? down"), "Indústria"),
    ({"Indústria"}, _re("^review:", "gameplay", "trailer", "patch", "update", "dlc", "remaster"), "Lançamentos & Atualizações"),
    ({"sociedade", "cultura", "politica"}, _re("condenad[oa]s?", "furtos?", "roubos?", r"assalt\w+", "pris[aã]o", "pres[oa]s?", "quadrilha",
                                               r"assassin\w+", "chacina", "homic[ií]dios?", "tr[aá]fico", "grileiros?"), "seguranca"),
    ({"politica"}, _re("tribut[aá]ria", "impostos?", "escala 5x2", "jornada", "sal[aá]rio m[ií]nimo", "empregos?"), "economia"),
    ({"IA & LLMs"}, _re("regression", r"estimat\w+", "causal", "bayesian", "statistical"), "Ciência de Dados & Estatística"),
]


def conferir(noticia: dict, rotulo: dict) -> list[dict]:
    """[{"campo", "sugestao"}] do que o guia indicaria. Vazio se está de acordo ou se a pessoa já confirmou."""
    if rotulo.get("unknown") or rotulo.get("checked"):
        return []
    avisos = [{"campo": "tema", "sugestao": sugestao} for temas, padrao, sugestao in REGRAS
              if rotulo["theme"] in temas and padrao.search(noticia["title"])]
    if rotulo["state"] == "Nacional" and noticia["source"] in FONTES_DE_FORA:
        avisos.append({"campo": "local", "sugestao": "Internacional"})
    return avisos

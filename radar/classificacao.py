"""
Classificação de tema e UF por palavras-chave.

É a linha de base (baseline) do projeto: simples, gratuita e reproduzível. A classificação
por LLM (próxima etapa) será comparada com ela no conjunto de avaliação.
"""

import re
from collections import Counter

VERSAO = "palavras-chave-v4"  # v2: tema Esportes; v3: tema Segurança Pública; v4: tema Cibersegurança

# Nomes próprios: exigem maiúscula e palavra inteira ("Acre" sim, "massacre" não).
NOMES_UF = {
    "DF": ["Brasília", "Distrito Federal", "Ceilândia", "Taguatinga", "BRB"],
    "SP": ["São Paulo", "Campinas", "USP", "Unicamp", "Ribeirão Preto"],
    "RJ": ["Rio de Janeiro", "Niterói", "Copacabana"],
    "MG": ["Minas Gerais", "Belo Horizonte", "Uberlândia"],
    "RS": ["Rio Grande do Sul", "Porto Alegre", "Caxias do Sul"],
    "PR": ["Paraná", "Curitiba", "Londrina"],
    "SC": ["Santa Catarina", "Florianópolis", "Joinville"],
    "BA": ["Bahia", "Salvador"],
    "CE": ["Ceará", "Fortaleza"],
    "PE": ["Pernambuco", "Recife"],
    "PB": ["Paraíba", "João Pessoa"],
    "GO": ["Goiás", "Goiânia"],
    "MT": ["Mato Grosso", "Cuiabá"],
    "MS": ["Mato Grosso do Sul"],
    "AM": ["Amazonas", "Manaus"],
    "PA": ["Pará", "Belém"],
    "MA": ["Maranhão", "São Luís"],
    "PI": ["Piauí", "Teresina"],
    "RN": ["Rio Grande do Norte"],
    "AL": ["Alagoas", "Maceió"],
    "SE": ["Sergipe", "Aracaju"],
    "ES": ["Espírito Santo"],
    "TO": ["Tocantins"],
    "RO": ["Rondônia", "Porto Velho"],
    "AC": ["Acre", "Rio Branco"],
    "AP": ["Amapá", "Macapá"],
    "RR": ["Roraima", "Boa Vista"],
}

# Cidades cujo nome também é palavra comum: só contam depois de "em" ("em Natal").
CIDADES_AMBIGUAS = {"Natal": "RN", "Vitória": "ES", "Palmas": "TO", "Santos": "SP", "Campo Grande": "MS"}

GENTILICOS = {
    "SP": ["paulista", "paulistano"], "RJ": ["fluminense", "carioca"], "MG": ["mineiro", "mineira"],
    "RS": ["gaúcho", "gaúcha"], "PR": ["paranaense"], "SC": ["catarinense"], "BA": ["baiano", "baiana"],
    "CE": ["cearense"], "PE": ["pernambucano", "pernambucana"], "PB": ["paraibano", "paraibana"],
    "GO": ["goiano", "goiana"], "MT": ["mato-grossense"], "MS": ["sul-mato-grossense"],
    "AM": ["amazonense"], "PA": ["paraense"], "MA": ["maranhense"], "PI": ["piauiense"],
    "RN": ["potiguar"], "AL": ["alagoano", "alagoana"], "SE": ["sergipano", "sergipana"],
    "ES": ["capixaba"], "DF": ["brasiliense"],
}


def _alternativas(palavras) -> str:
    # As mais longas primeiro: "Mato Grosso do Sul" precisa vencer "Mato Grosso".
    return "|".join(re.escape(p) for p in sorted(palavras, key=len, reverse=True))


_NOME_PARA_UF = {n: uf for uf, nomes in NOMES_UF.items() for n in nomes}
_GENT_PARA_UF = {g: uf for uf, gs in GENTILICOS.items() for g in gs}
_RE_NOME = re.compile(rf"(?<![\w-])({_alternativas(_NOME_PARA_UF)})(?![\w-])")
_RE_AMBIGUA = re.compile(rf"\bem ({_alternativas(CIDADES_AMBIGUAS)})(?![\w-])")
_RE_GENT = re.compile(rf"(?<![\w-])({_alternativas(_GENT_PARA_UF)})s?(?![\w-])", re.IGNORECASE)
_RE_SIGLA = re.compile(rf"(?:\(|/|\bem )({'|'.join(NOMES_UF)})(?![\w-])")


def _ufs(texto: str) -> Counter:
    achadas = Counter()
    achadas.update(_NOME_PARA_UF[m] for m in _RE_NOME.findall(texto))
    achadas.update(CIDADES_AMBIGUAS[m] for m in _RE_AMBIGUA.findall(texto))
    achadas.update(_GENT_PARA_UF[m.lower()] for m in _RE_GENT.findall(texto))
    achadas.update(_RE_SIGLA.findall(texto))
    return achadas


def detectar_uf(titulo: str, resumo: str, padrao: str) -> str:
    """O título vale mais que o resumo. Empate entre UFs: mantém o padrão da fonte."""
    for texto in (titulo, resumo):
        achadas = _ufs(texto).most_common(2)
        if not achadas:
            continue
        if len(achadas) == 1 or achadas[0][1] > achadas[1][1]:
            return achadas[0][0]
        return padrao
    return padrao


# "*" no fim aceita qualquer terminação (vacin* = vacina, vacinação...).
PALAVRAS_TEMA = {
    "agro": ["soja", "milho", "agro*", "pecuári*", "safra*", "carne bovina", "embrapa", "lavoura*", "bovino*", "suíno*"],
    "clima": ["chuva*", "onda de calor", "inmet", "frente fria", "clima", "climátic*", "desmatamento", "queimada*",
              "el niño", "enchente*", "ambiental"],
    "cultura": ["cinema", "música", "teatro", "exposição", "festival", "museu*", "cultura", "cultural", "carnaval"],
    "economia": ["pib", "inflação", "dólar", "bancos", "juros", "exportaç*", "desemprego", "ipca", "selic", "varejo",
                 "indústria", "salário mínimo", "construção civil"],
    "ciberseguranca": ["cibersegurança", "ciberataque*", "ataque hacker", "ataques hackers", "hackers", "ransomware", "malware",
                       "vazamento de dados", "dados vazados", "vulnerabilidade*", "phishing", "segurança cibernética"],
    "tecnologia": ["big tech*", "inteligência artificial", "tecnologia*", "software", "internet"],
    "saude": ["saúde", "sus", "vacin*", "hospita*", "anvisa", "dengue", "mpox", "doença*", "médic*"],
    "educacao": ["enem", "escola*", "educação", "universidade*", "professor*", "inep", "mec", "docente*"],
    "esportes": ["futebol", "campeonato*", "brasileirão", "copa do mundo", "olimpíada*", "olímpic*", "paralímpic*", "atleta*",
                 "vôlei", "basquete", "seleção brasileira"],
    "seguranca": ["polícia civil", "polícia militar", "quadrilha*", "homicídio*", "assassinat*", "feminicídio*", "tráfico",
                  "furto*", "roubo*", "assalt*", "chacina*", "massacre*", "facç*", "milícia*", "grileiro*", "prisão preventiva",
                  "golpistas", "estupro*", "criminos*"],
    "politica": ["congresso", "senado", "câmara dos deputados", "stf", "ministro", "ministra", "presidente lula",
                 "eleiç*", "governador*", "polícia federal", "tse"],
}


def _re_palavras(palavras) -> re.Pattern:
    partes = [re.escape(p[:-1]) + r"\w*" if p.endswith("*") else re.escape(p) for p in palavras]
    return re.compile(rf"(?<!\w)(?:{'|'.join(partes)})(?!\w)", re.IGNORECASE)


_RE_TEMAS = {tema: _re_palavras(ps) for tema, ps in PALAVRAS_TEMA.items()}
_RE_DADOS = _re_palavras([
    "inteligência artificial", "aprendizado de máquina", "machine learning", "deep learning", "ciência de dados",
    "big data", "algoritmo*", "redes neurais", "rede neural", "modelo de linguagem", "modelos de linguagem",
    "estatístic*", "computação", "computacional", "computacionais",
])
_RE_SIGLA_IA = re.compile(r"(?<!\w)IAs?(?!\w)")


def detectar_tema(titulo: str, resumo: str, padrao: str = "sociedade") -> str:
    """Palavra no título vale 2, no resumo vale 1. Ganha o tema com mais pontos."""
    pontos = {t: 2 * len(r.findall(titulo)) + len(r.findall(resumo)) for t, r in _RE_TEMAS.items()}
    melhor = max(pontos, key=pontos.get)
    return melhor if pontos[melhor] else padrao


def fala_de_dados(texto: str) -> bool:
    return bool(_RE_DADOS.search(texto) or _RE_SIGLA_IA.search(texto))

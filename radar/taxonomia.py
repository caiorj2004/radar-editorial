"""
Temas e locais aceitos. É a lista oficial, usada pelo LLM e, depois, na rotulagem e na avaliação.
Cada tema pertence a uma seção só, então escolher o tema já define a seção.
Mudar esta lista depois de rotular obriga a rever os rótulos.
"""

# Aumente ao mudar os temas: o LLM reclassifica o que foi classificado com a lista anterior.
# 2: entra Segurança Pública, antes dentro de Sociedade.
# 3: "eSports & Brasil" vira "eSports"; "Lançamentos & Remakes" vira "Lançamentos & Atualizações"; regra de cibersegurança.
# 4: entra Cibersegurança (aprovado pelo Caio em 21/12). Só as notícias que falam do assunto são refeitas.
VERSAO = 4
# Mudanças que valem só para parte das notícias: versão → padrão do texto das notícias afetadas.
# A notícia classificada com a lista anterior só é refeita se o padrão aparece no título ou no trecho.
AFETADAS = {4: r"(?i)\b(hacker\w*|hackead\w*|hacked|ciber\w*|cyber\w*|ransomware|malware|spyware|phishing|"
               r"vulnerabilidade\w*|vulnerabilit\w*|exploit\w*|vazament\w* de dados|vazaram|dados vazados|data breach|breach|"
               r"leaked|ddos|invas[ãa]o de sistema\w*|senhas?|passwords?|passcode|criptograf\w*|encryption|decrypt\w*|"
               r"ataque\w* digita\w*|backdoor|zero-day|botnet|trojan|worm|sequestro de dados|engenharia social|AI Hulud)\b"}

# Temas que só mudaram de nome: histórico e rótulos antigos são convertidos na leitura.
RENOMEADOS = {"eSports & Brasil": "eSports", "Lançamentos & Remakes": "Lançamentos & Atualizações"}

TEMAS = {
    "geral": {
        "politica": "governo, Congresso, Judiciário, eleições, investigações sobre autoridades, relações entre países",
        "economia": "inflação, PIB, juros, emprego, empresas, finanças públicas, comércio, indústria",
        "agro": "agricultura, pecuária, safra, preço e produção de alimentos no campo",
        "clima": "previsão do tempo, desastres naturais, desmatamento, queimadas, conservação, política ambiental",
        "cultura": "cinema, música, literatura, TV, festivais, patrimônio, celebridades",
        "tecnologia": "tecnologia e internet para o público geral, plataformas, telecomunicações, falhas e quedas de serviços populares",
        "saude": "doenças, vacinas, hospitais, SUS, medicamentos, vigilância sanitária",
        "educacao": "escolas, universidades, Enem, professores, políticas de ensino",
        "ciencia": "descobertas e pesquisas científicas que não sejam de dados, IA ou computação",
        "esportes": "competições, atletas, clubes e políticas do esporte tradicional",
        "seguranca": "crimes, violência, polícia, prisões (inclusive de hackers), facções, golpes e fraudes contra pessoas",
        "ciberseguranca": "ataques a sistemas, vazamento de dados, ransomware e malware, vulnerabilidades, proteção de dados e segurança envolvendo IA",
        "sociedade": "incêndios e acidentes, loterias, direitos humanos, religião, serviços e o que não couber nos outros",
    },
    "dados_ia": {
        "Mercado & Tendências": "produtos, empresas, carreira, ferramentas e debates sobre dados e IA",
        "IA & LLMs": "modelos, treinamento, agentes, pesquisa em aprendizado de máquina e IA, inclusive pesquisa acadêmica sobre robustez de modelos",
        "Matemática & Criptografia": "resultados teóricos de matemática e criptografia",
        "Ciência de Dados & Estatística": "métodos estatísticos, inferência, análise de dados e dados aplicados à ciência",
        "Computação & HPC": "hardware, sistemas, linguagens, desempenho, computação de alto desempenho e falhas de software sem ataque",
    },
    "games": {
        "Comunidade Indie & IA/Devs": "jogos independentes, modding, bastidores e técnicas de desenvolvimento",
        "Lançamentos & Atualizações": "o que muda para quem joga: anúncios, lançamentos, análises, versões e atualizações, mesmo de jogos antigos",
        "eSports": "campeonatos, times, jogadores e ligas de jogos eletrônicos, de qualquer país",
        "Indústria": "empresas de games, vendas, contratações, demissões, aquisições e regulação",
    },
}

def afetada(n: dict, versao_feita: int | None) -> bool:
    """A notícia classificada com a lista `versao_feita` precisa ser refeita com a lista atual?"""
    import re
    if not versao_feita:
        return True
    for versao in range(versao_feita + 1, VERSAO + 1):
        padrao = AFETADAS.get(versao)
        if padrao is None or re.search(padrao, f"{n.get('title', '')} {n.get('summary', '')}"):
            return True
    return False


SECAO_DO_TEMA = {tema: secao for secao, temas in TEMAS.items() for tema in temas}

UFS = ["AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI",
       "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"]
REGIOES = ["Norte", "Nordeste", "Centro-Oeste", "Sudeste", "Sul"]
LOCAIS = UFS + REGIOES + ["Nacional", "Internacional"]


# No LLM o tema vai com a seção na frente ("games/Indústria"). Sem ela, "Indústria" e
# "Mercado & Tendências" são ambíguos e notícias de games acabavam em outras seções.
TEMA_DO_ROTULO = {f"{secao}/{tema}": tema for tema, secao in SECAO_DO_TEMA.items()}

NOME_DA_SECAO = {
    "geral": "Notícias gerais",
    "dados_ia": "Ciência de dados, IA, matemática e computação, para quem trabalha ou pesquisa na área",
    "games": "Videogames: tudo que trata de jogos eletrônicos, seus estúdios, profissionais, eventos e acessórios",
}


def descrever() -> str:
    """Lista de temas em texto, por seção, para o prompt."""
    partes = []
    for secao, temas in TEMAS.items():
        partes.append(f"\n{NOME_DA_SECAO[secao]}")
        partes += [f"- {secao}/{tema}: {desc}" for tema, desc in temas.items()]
    return "\n".join(partes).strip()

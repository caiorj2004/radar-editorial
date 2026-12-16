"""
Temas e locais aceitos. É a lista oficial, usada pelo LLM e, depois, na rotulagem e na avaliação.
Cada tema pertence a uma seção só, então escolher o tema já define a seção.
Mudar esta lista depois de rotular obriga a rever os rótulos.
"""

# Aumente ao mudar os temas: o LLM reclassifica o que foi classificado com a lista anterior.
# 2: entra Segurança Pública, antes dentro de Sociedade.
# 3: "eSports & Brasil" vira "eSports"; "Lançamentos & Remakes" vira "Lançamentos & Atualizações"; regra de cibersegurança.
VERSAO = 3

# Temas que só mudaram de nome: histórico e rótulos antigos são convertidos na leitura.
RENOMEADOS = {"eSports & Brasil": "eSports", "Lançamentos & Remakes": "Lançamentos & Atualizações"}

TEMAS = {
    "geral": {
        "politica": "governo, Congresso, Judiciário, eleições, investigações sobre autoridades, relações entre países",
        "economia": "inflação, PIB, juros, emprego, empresas, finanças públicas, comércio, indústria",
        "agro": "agricultura, pecuária, safra, preço e produção de alimentos no campo",
        "clima": "previsão do tempo, desastres naturais, desmatamento, queimadas, conservação, política ambiental",
        "cultura": "cinema, música, literatura, TV, festivais, patrimônio, celebridades",
        "tecnologia": "tecnologia e internet para o público geral, plataformas, telecomunicações, vazamentos e falhas em serviços populares",
        "saude": "doenças, vacinas, hospitais, SUS, medicamentos, vigilância sanitária",
        "educacao": "escolas, universidades, Enem, professores, políticas de ensino",
        "ciencia": "descobertas e pesquisas científicas que não sejam de dados, IA ou computação",
        "esportes": "competições, atletas, clubes e políticas do esporte tradicional",
        "seguranca": "crimes, violência, polícia, prisões, facções, golpes e fraudes contra pessoas",
        "sociedade": "incêndios e acidentes, loterias, direitos humanos, religião, serviços e o que não couber nos outros",
    },
    "dados_ia": {
        "Mercado & Tendências": "produtos, empresas, carreira, ferramentas e debates sobre dados e IA",
        "IA & LLMs": "modelos, treinamento, agentes, pesquisa em aprendizado de máquina e IA e ataques ao próprio modelo",
        "Matemática & Criptografia": "resultados teóricos de matemática e criptografia",
        "Ciência de Dados & Estatística": "métodos estatísticos, inferência, análise de dados e dados aplicados à ciência",
        "Computação & HPC": "hardware, sistemas, linguagens, desempenho, computação de alto desempenho, malware e falhas de software",
    },
    "games": {
        "Comunidade Indie & IA/Devs": "jogos independentes, modding, bastidores e técnicas de desenvolvimento",
        "Lançamentos & Atualizações": "o que muda para quem joga: anúncios, lançamentos, análises, versões e atualizações, mesmo de jogos antigos",
        "eSports": "campeonatos, times, jogadores e ligas de jogos eletrônicos, de qualquer país",
        "Indústria": "empresas de games, vendas, contratações, demissões, aquisições e regulação",
    },
}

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

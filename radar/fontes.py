"""Lista das fontes coletadas. Para incluir um feed RSS/Atom, basta acrescentar um item em FEEDS."""

# Usado para nos identificarmos aos sites. Ajuste se o repositório tiver outro nome.
REPOSITORIO = "https://github.com/caiorj2004/radar-editorial"

DADOS_ESTATISTICA = "Ciência de Dados & Estatística"


def _agencia_brasil(editoria: str, tema: str | None, **extra) -> dict:
    """tema=None deixa a classificação por palavras-chave decidir."""
    return {
        "nome": f"Agência Brasil ({editoria})",
        "fonte": "Agência Brasil",
        "url": f"https://agenciabrasil.ebc.com.br/rss/{editoria}/feed.xml",
        "secao": "geral",
        "tema": tema,
        "pais": "Brasil",
        "local": "Nacional",
        "limite": 10,
        **extra,
    }


# A ordem importa: se a mesma notícia aparece em dois feeds, vale o primeiro.
# Por isso as editorias específicas vêm antes de "geral".
FEEDS = [
    _agencia_brasil("politica", "politica"),
    _agencia_brasil("justica", "politica"),
    _agencia_brasil("economia", "economia"),
    _agencia_brasil("meio-ambiente", "clima"),
    _agencia_brasil("cultura", "cultura"),
    _agencia_brasil("saude", "saude"),
    _agencia_brasil("educacao", "educacao"),
    _agencia_brasil("esportes", "esportes"),
    _agencia_brasil("internacional", None, pais="Global", local="Internacional"),
    _agencia_brasil("direitos-humanos", None),
    _agencia_brasil("geral", None),
    {
        "nome": "G1 Agro", "fonte": "G1 Agro",
        "url": "https://g1.globo.com/rss/g1/economia/agronegocios/",
        "secao": "geral", "tema": "agro", "pais": "Brasil", "local": "Nacional", "limite": 100,
    },
    {
        "nome": "G1 Cultura", "fonte": "G1 Cultura",
        "url": "https://g1.globo.com/rss/g1/pop-arte/",
        "secao": "geral", "tema": "cultura", "pais": "Brasil", "local": "Nacional", "limite": 30,
    },
    # A FAPESP cobre toda a ciência. Só vai para Dados & IA o que fala de dados ou IA;
    # o restante fica em Notícias Gerais, tema Ciência.
    {
        "nome": "Agência FAPESP", "fonte": "Agência FAPESP",
        "url": "https://agencia.fapesp.br/rss",
        "secao": "geral", "tema": "ciencia", "pais": "Brasil", "local": "Nacional", "limite": 30,
        "tema_se_dados": DADOS_ESTATISTICA,
    },
    {
        "nome": "arXiv cs.LG", "fonte": "arXiv (cs.LG)",
        "url": "https://rss.arxiv.org/rss/cs.LG",
        "secao": "dados_ia", "tema": "IA & LLMs", "pais": "Global", "local": "Internacional", "limite": 8,
    },
    {
        "nome": "arXiv stat.ML", "fonte": "arXiv (stat.ML)",
        "url": "https://rss.arxiv.org/rss/stat.ML",
        "secao": "dados_ia", "tema": DADOS_ESTATISTICA, "pais": "Global", "local": "Internacional", "limite": 8,
    },
    {
        "nome": "Hugging Face Blog", "fonte": "Hugging Face Blog",
        "url": "https://huggingface.co/blog/feed.xml",
        "secao": "dados_ia", "tema": "IA & LLMs", "pais": "Global", "local": "Internacional", "limite": 15,
    },
    {
        "nome": "Nintendo Life", "fonte": "Nintendo Life",
        "url": "https://www.nintendolife.com/feeds/latest",
        "secao": "games", "tema": "Lançamentos & Atualizações", "pais": "Global", "local": "Internacional", "limite": 15,
    },
    {
        "nome": "Game Developer", "fonte": "Game Developer",
        "url": "https://www.gamedeveloper.com/rss.xml",
        "secao": "games", "tema": "Comunidade Indie & IA/Devs", "pais": "Global", "local": "Internacional", "limite": 30,
    },
    {
        "nome": "GamesIndustry.biz", "fonte": "GamesIndustry.biz",
        "url": "https://www.gamesindustry.biz/feed",
        "secao": "games", "tema": "Indústria", "pais": "Global", "local": "Internacional", "limite": 30,
    },
]

# O Hacker News não entende "OR": cada termo é uma busca. Só entram textos com
# um mínimo de pontos, para ficar o que a comunidade de fato discutiu.
HACKER_NEWS = {
    "nome": "Hacker News",
    "termos": ["LLM", "AI agents", "machine learning", "data science"],
    "pontos_minimos": 20,
    "dias": 7,
    "por_termo": 10,
    "secao": "dados_ia",
    "tema": "Mercado & Tendências",
}

IBGE = {"nome": "IBGE Notícias", "url": "https://servicodados.ibge.gov.br/api/v3/noticias/?qtd=20"}

"""
Lógica da página "pergunte às notícias", separada da tela (web/app.py) para poder ser testada.

Baixa o histórico de notícias do repositório público no GitHub, monta a busca, responde com o agente
(radar/agente.py) e registra pergunta, custo, tempo e voto (radar/registro.py).
"""
import os
import tempfile
import time
import traceback
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from radar import agente, busca, coleta, historico, llm, registro

REPOSITORIO = "caiorj2004/radar-editorial"
MESES = 2  # o agente olha no máximo 31 dias para trás
AVISO = ("**Versão de teste.** As respostas são escritas por modelos de linguagem a partir das notícias coletadas "
         "nos últimos 31 dias e podem conter erros: confira as fontes. As perguntas ficam registradas, sem identificar "
         f"você, para medir a qualidade. Limite de {registro.POR_VISITANTE} perguntas por pessoa por dia.")
EXEMPLOS = ["Quais as últimas novidades no cenário de IA?", "Alguma novidade na comunidade de recompilação de jogos?",
            "Últimas notícias de impacto no Brasil", "Preço do dólar e do bitcoin"]


class Base:
    """Histórico baixado do GitHub e índice de busca."""

    def __init__(self, modelo):
        pasta = Path(tempfile.mkdtemp(prefix="historico-"))
        mes = datetime.now(coleta.BRT).date().replace(day=1)
        for k in range(MESES):
            nome = (mes - timedelta(days=28 * k)).strftime("%Y-%m")
            url = f"https://raw.githubusercontent.com/{REPOSITORIO}/main/dados/historico/{nome}.jsonl"
            try:
                (pasta / f"{nome}.jsonl").write_bytes(urllib.request.urlopen(url, timeout=60).read())
            except OSError as erro:
                print(f"Sem {nome}: {erro}", flush=True)
        noticias = list(historico.carregar(pasta).values())
        if not noticias:
            raise RuntimeError("Nenhuma notícia baixada do GitHub")
        self.indice = busca.Busca(noticias, modelo)
        self.total, self.quando = len(noticias), datetime.now(coleta.BRT)


def visitante(ip: str, navegador: str) -> str:
    return registro.visitante(ip, navegador, os.environ.get("SAL_VISITANTE", ""), registro.hoje())


def responder(texto: str, quem: str, base: Base, reg: registro.Registro) -> dict:
    """{"texto": Markdown para a tela, "id": id do registro ou None, "votar": se mostra os votos, "rodape": str}."""
    texto = " ".join((texto or "").split())[:agente.TAMANHO_PERGUNTA]
    if len(texto) < 4:
        return {"texto": "Escreva uma pergunta sobre as notícias.", "id": None, "votar": False, "rodape": ""}
    aviso = reg.limite(quem)
    if aviso:
        return {"texto": aviso, "id": None, "votar": False, "rodape": ""}
    comeco, r, erro = time.monotonic(), None, ""
    try:
        r = agente.perguntar(texto, base.indice, llm.ler_chave())
        saida = agente.formatar(r)
    except llm.LimiteAtingido:
        erro, saida = "cota", "Os modelos atingiram o limite de uso agora. Tente de novo mais tarde."
    except Exception as falha:  # o erro vai para o registro; a pessoa vê uma mensagem simples
        traceback.print_exc()
        erro, saida = f"{type(falha).__name__}: {falha}", "Algo deu errado ao responder. Tente de novo em instantes."
    segundos = time.monotonic() - comeco
    pid = reg.registrar(quem, texto, r, segundos, agente.versao(), erro)
    rodape = f"Respondido em {segundos:.0f} s, com notícias até {base.quando:%d/%m às %H:%M}." if r else ""
    return {"texto": saida, "id": pid, "votar": bool(r and r["respondeu"]), "rodape": rodape}

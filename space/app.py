"""
Radar Editorial: "pergunte às notícias", no Hugging Face Space.

Baixa o histórico de notícias do repositório público no GitHub, monta a busca e responde com o agente
(radar/agente.py). Cada pergunta, custo, tempo e voto vai para o Postgres (radar/registro.py).
Secrets do Space: GROQ_API_KEY, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, DATABASE_URL e SAL_VISITANTE.
"""
import os
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ if (RAIZ / "radar").exists() else RAIZ.parent))

import gradio as gr  # noqa: E402

from radar import agente, busca, coleta, historico, llm, registro  # noqa: E402

REPOSITORIO = "caiorj2004/radar-editorial"
ATUALIZAR = 3600  # segundos entre atualizações do histórico
MESES = 2  # o agente olha no máximo 31 dias para trás
AVISO = ("**Versão de teste.** As respostas são escritas por modelos de linguagem a partir das notícias coletadas "
         "nos últimos 31 dias e podem conter erros: confira as fontes. As perguntas ficam registradas, sem identificar "
         f"você, para medir a qualidade. Limite de {registro.POR_VISITANTE} perguntas por pessoa por dia.")
EXEMPLOS = ["Quais as últimas novidades no cenário de IA?", "Alguma novidade na comunidade de recompilação de jogos?",
            "Últimas notícias de impacto no Brasil", "Preço do dólar e do bitcoin"]


class Base:
    """Histórico e índice de busca, trocados de hora em hora sem parar as perguntas em andamento."""

    def __init__(self):
        self.indice, self.quando, self.total = None, None, 0
        self.trava = threading.Lock()

    def baixar(self) -> None:
        pasta = Path(tempfile.mkdtemp(prefix="historico-"))
        hoje = datetime.now(coleta.BRT).date().replace(day=1)
        for k in range(MESES):
            mes = (hoje - timedelta(days=28 * k)).strftime("%Y-%m")
            url = f"https://raw.githubusercontent.com/{REPOSITORIO}/main/dados/historico/{mes}.jsonl"
            try:
                (pasta / f"{mes}.jsonl").write_bytes(urllib.request.urlopen(url, timeout=60).read())
            except OSError as erro:
                print(f"Sem {mes}: {erro}", flush=True)
        noticias = list(historico.carregar(pasta).values())
        if not noticias:
            raise RuntimeError("Nenhuma notícia baixada do GitHub")
        indice = busca.Busca(noticias, MODELO)
        with self.trava:
            self.indice, self.quando, self.total = indice, datetime.now(coleta.BRT), len(noticias)
        print(f"Base: {len(noticias)} notícias", flush=True)

    def manter_atualizada(self) -> None:
        while True:
            time.sleep(ATUALIZAR)
            try:
                self.baixar()
                if datetime.now(coleta.BRT).hour == 4:  # uma vez por dia: apaga registros com mais de um ano
                    REGISTRO.manter()
            except Exception:  # uma falha não derruba o Space: fica a base anterior
                traceback.print_exc()


MODELO = busca.carregar_modelo()
BASE = Base()
BASE.baixar()
threading.Thread(target=BASE.manter_atualizada, daemon=True).start()
REGISTRO = registro.Registro()
SAL = os.environ.get("SAL_VISITANTE", "")
CHAVE = llm.ler_chave()


def quem(pedido: gr.Request) -> str:
    cabecalhos = {k.lower(): v for k, v in (pedido.headers or {}).items()} if pedido else {}
    ip = cabecalhos.get("x-forwarded-for", "").split(",")[0].strip() or (pedido.client.host if pedido and pedido.client else "")
    return registro.visitante(ip, cabecalhos.get("user-agent", ""), SAL, registro.hoje())


def perguntar(texto: str, pedido: gr.Request):
    texto = " ".join((texto or "").split())
    if len(texto) < 4:
        return "Escreva uma pergunta sobre as notícias.", None, gr.update(visible=False), ""
    visitante = quem(pedido)
    aviso = REGISTRO.limite(visitante)
    if aviso:
        return aviso, None, gr.update(visible=False), ""
    comeco, r, erro = time.monotonic(), None, ""
    try:
        r = agente.perguntar(texto, BASE.indice, CHAVE)
        saida = agente.formatar(r)
    except llm.LimiteAtingido:
        erro, saida = "cota", "Os modelos atingiram o limite de uso agora. Tente de novo mais tarde."
    except Exception as falha:  # o erro vai para o registro; a pessoa vê uma mensagem simples
        traceback.print_exc()
        erro, saida = f"{type(falha).__name__}: {falha}", "Algo deu errado ao responder. Tente de novo em instantes."
    segundos = time.monotonic() - comeco
    pid = REGISTRO.registrar(visitante, texto, r, segundos, agente.versao(), erro)
    rodape = f"Respondido em {segundos:.0f} s com notícias até {BASE.quando:%d/%m %H:%M}." if r else ""
    return saida, pid, gr.update(visible=bool(r and r["respondeu"])), rodape


def votar(pid, voto: int, pedido: gr.Request) -> str:
    if pid is None:
        return ""
    REGISTRO.votar(pid, quem(pedido), voto)
    return "Obrigado pelo voto."


def votar_util(pid, pedido: gr.Request) -> str:
    return votar(pid, 1, pedido)


def votar_ruim(pid, pedido: gr.Request) -> str:
    return votar(pid, -1, pedido)


with gr.Blocks(title="Radar Editorial: pergunte às notícias") as app:
    gr.Markdown("# Radar Editorial: pergunte às notícias\n"
                "Perguntas sobre o que saiu nas últimas semanas em IA, dados, games, Brasil e mundo. "
                "[Painel de notícias](https://caiorj2004.github.io/radar-editorial/) · "
                "[Código e avaliação](https://github.com/caiorj2004/radar-editorial)")
    gr.Markdown(AVISO)
    pergunta = gr.Textbox(label="Sua pergunta", placeholder="Ex.: Quais as últimas novidades no cenário de IA?",
                          max_length=agente.TAMANHO_PERGUNTA, lines=2)
    enviar = gr.Button("Perguntar", variant="primary")
    gr.Examples(EXEMPLOS, inputs=pergunta)
    resposta = gr.Markdown()
    rodape = gr.Markdown()
    pid = gr.State(None)
    with gr.Row(visible=False) as votos:
        util = gr.Button("👍 Útil", size="sm")
        ruim = gr.Button("👎 Com problema", size="sm")
        obrigado = gr.Markdown()
    for gatilho in (enviar.click, pergunta.submit):
        gatilho(perguntar, pergunta, [resposta, pid, votos, rodape], concurrency_limit=2).then(lambda: "", None, obrigado)
    util.click(votar_util, pid, obrigado)
    ruim.click(votar_ruim, pid, obrigado)

if __name__ == "__main__":
    app.queue(default_concurrency_limit=2).launch()

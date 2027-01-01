"""
Radar Editorial: "pergunte às notícias", no Streamlit Community Cloud.

Secrets do app (no painel do Streamlit, em formato TOML): GROQ_API_KEY, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY,
DATABASE_URL e SAL_VISITANTE. O Streamlit também os entrega como variáveis de ambiente, que o código já lê.
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import streamlit as st  # noqa: E402

import servico  # noqa: E402
from radar import busca, registro  # noqa: E402

st.set_page_config(page_title="Radar Editorial: pergunte às notícias", page_icon="📰", layout="centered")


@st.cache_resource(show_spinner=False)
def modelo():
    return busca.carregar_modelo()


@st.cache_resource(show_spinner=False)
def reg():
    return registro.Registro()


@st.cache_resource(ttl=3600, show_spinner="Carregando as notícias…")
def base():  # refeita de hora em hora, com as notícias novas da coleta
    try:
        reg().manter()  # aproveita a hora para apagar registros com mais de um ano
    except Exception as erro:  # a manutenção não pode impedir a página de abrir
        print(f"Manutenção do registro falhou: {erro}", flush=True)
    return servico.Base(modelo())


def quem() -> str:
    """Visitante anônimo do dia. Sem IP disponível, vale a sessão do navegador."""
    cabecalhos = st.context.headers or {}
    ip = st.context.ip_address or cabecalhos.get("X-Forwarded-For", "").split(",")[0].strip()
    if not ip:
        ip = st.session_state.setdefault("sessao", uuid.uuid4().hex)
    return servico.visitante(ip, cabecalhos.get("User-Agent", ""))


st.title("📰 Radar Editorial: pergunte às notícias")
# Carrega as notícias ao abrir a página, e não no clique: em 01/01/2027 a primeira pergunta depois do deploy
# esperou o download do modelo e das notícias, e a página voltou em branco, sem resposta nem registro.
BASE = base()
st.markdown("Perguntas sobre o que saiu nas últimas semanas em IA, dados, games, Brasil e mundo. "
            "[Painel de notícias](https://caiorj2004.github.io/radar-editorial/) · "
            "[Código e avaliação](https://github.com/caiorj2004/radar-editorial)")
st.info(servico.AVISO)

colunas = st.columns(2)
for i, exemplo in enumerate(servico.EXEMPLOS):
    if colunas[i % 2].button(exemplo, use_container_width=True):
        st.session_state["pergunta"] = exemplo

with st.form("perguntar"):
    texto = st.text_area("Sua pergunta", key="pergunta", max_chars=300,
                         placeholder="Ex.: Quais as últimas novidades no cenário de IA?")
    enviar = st.form_submit_button("Perguntar", type="primary")

if enviar:
    with st.spinner("Buscando nas notícias e escrevendo a resposta (cerca de 30 s)…"):
        st.session_state["resposta"] = servico.responder(texto, quem(), BASE, reg())
        st.session_state["votou"] = None

resposta = st.session_state.get("resposta")
if resposta:
    st.markdown(resposta["texto"])
    if resposta["rodape"]:
        st.caption(resposta["rodape"])
    if resposta["votar"]:
        voto = st.feedback("thumbs", key=f"voto-{resposta['id']}")
        if voto is not None and voto != st.session_state.get("votou"):
            reg().votar(resposta["id"], quem(), 1 if voto == 1 else -1)
            st.session_state["votou"] = voto
            st.caption("Obrigado pelo voto.")

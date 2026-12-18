"""
Cotações para o agente. Notícia não serve para isso: o valor muda todo dia e costuma ficar fora do trecho do feed.

- dólar: PTAX, a taxa oficial do Banco Central, divulgada uma vez por dia útil;
- bitcoin: CoinGecko, quase em tempo real.

Cada cotação volta no formato de uma notícia, para passar pelas mesmas regras de citação e conferência do agente.
"""

import json
import time
import urllib.parse
from datetime import datetime, timedelta

from .coleta import BRT, baixar

VALIDADE = 300  # segundos em que o mesmo valor é reaproveitado
_guardadas = {}


def _real(valor: float, casas: int = 2) -> str:
    return f"{valor:,.{casas}f}".translate(str.maketrans(",.", ".,"))


def _variacao(v: float) -> str:
    return f"{'alta' if v >= 0 else 'queda'} de {_real(abs(v))}%"


def _item(chave: str, titulo: str, fonte: str, quando: datetime, texto: str, url: str) -> dict:
    return {"id": f"cotacao-{chave}", "title": titulo, "source": fonte, "publishedAt": quando.isoformat(timespec="seconds"),
            "summary": texto, "url": url}


def ler_dolar(bruto: bytes) -> dict:
    """Duas últimas PTAX, da mais nova para a mais antiga."""
    nova, *resto = json.loads(bruto)["value"]
    quando = datetime.fromisoformat(nova["dataHoraCotacao"][:19]).replace(tzinfo=BRT)
    venda = nova["cotacaoVenda"]
    texto = (f"PTAX de fechamento de {quando:%d/%m/%Y}: venda a R$ {_real(venda, 4)} e compra a R$ {_real(nova['cotacaoCompra'], 4)}. "
             "É a taxa oficial, divulgada uma vez por dia útil; casas de câmbio e cartões cobram outros valores.")
    if resto:
        anterior = resto[0]["cotacaoVenda"]
        dia = datetime.fromisoformat(resto[0]["dataHoraCotacao"][:19])
        texto += f" {_variacao(100 * (venda / anterior - 1)).capitalize()} em relação a {dia:%d/%m/%Y}."
    return _item("dolar", f"Dólar a R$ {_real(venda, 4)}", "Banco Central", quando, texto,
                 "https://www.bcb.gov.br/estabilidadefinanceira/historicocotacoes")


def ler_bitcoin(bruto: bytes) -> dict:
    b = json.loads(bruto)["bitcoin"]
    quando = datetime.fromtimestamp(b["last_updated_at"], BRT)
    texto = (f"Em {quando:%d/%m/%Y}, às {quando:%H:%M} de Brasília: R$ {_real(b['brl'], 0)} ou US$ {_real(b['usd'], 0)}. "
             f"{_variacao(b['brl_24h_change']).capitalize()} em reais nas últimas 24 horas.")
    return _item("bitcoin", f"Bitcoin a R$ {_real(b['brl'], 0)}", "CoinGecko", quando, texto,
                 "https://www.coingecko.com/pt/moedas/bitcoin")


def _url_dolar(hoje: datetime) -> str:
    # Dez dias para trás garantem duas cotações mesmo com feriado emendado.
    inicio = hoje - timedelta(days=10)
    consulta = urllib.parse.urlencode({
        "@i": f"'{inicio:%m-%d-%Y}'", "@f": f"'{hoje + timedelta(days=1):%m-%d-%Y}'",
        "$orderby": "dataHoraCotacao desc", "$top": 2, "$format": "json"}, quote_via=urllib.parse.quote)
    return ("https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/"
            f"CotacaoDolarPeriodo(dataInicial=@i,dataFinalCotacao=@f)?{consulta}")


FONTES = {
    "dolar": lambda: ler_dolar(baixar(_url_dolar(datetime.now(BRT)))),
    "bitcoin": lambda: ler_bitcoin(baixar("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd,brl"
                                          "&include_last_updated_at=true&include_24hr_change=true")),
}


def consultar(moedas: list[str]) -> list[dict]:
    """As que responderem. Uma API fora do ar não derruba a resposta: o agente diz que não encontrou."""
    saida = []
    for m in dict.fromkeys(moedas):
        if m not in FONTES:
            continue
        quando, item = _guardadas.get(m, (0, None))
        if time.monotonic() - quando > VALIDADE or item is None:
            try:
                item = FONTES[m]()
                _guardadas[m] = (time.monotonic(), item)
            except Exception as erro:  # rede ou formato inesperado
                print(f"Cotação de {m} indisponível: {erro}")
                continue
        saida.append(item)
    return saida

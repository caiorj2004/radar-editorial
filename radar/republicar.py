"""Refaz site/dados/noticias.json e rastreamento.json a partir do histórico, sem coletar. Uso: python -m radar.republicar"""

import json
from datetime import datetime

from . import coleta, historico, rastreamento


def republicar(pasta=coleta.PASTA_HISTORICO, arquivo=coleta.ARQUIVO_PAINEL) -> dict:
    anterior = json.loads(arquivo.read_text(encoding="utf-8"))  # mantém a hora e a situação da última coleta
    base, quando = historico.carregar(pasta), datetime.fromisoformat(anterior["updatedAt"])
    rastreamento.gravar(base, anterior["sources"], quando, arquivo=arquivo.parent / rastreamento.ARQUIVO.name)
    return historico.publicar(arquivo, base, anterior["sources"], quando)


if __name__ == "__main__":
    print(f"{republicar()['count']} notícias no painel.")

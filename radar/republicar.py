"""Refaz site/dados/noticias.json a partir do histórico, sem coletar. Uso: python -m radar.republicar"""

import json
from datetime import datetime

from . import coleta, historico


def republicar(pasta=coleta.PASTA_HISTORICO, arquivo=coleta.ARQUIVO_PAINEL) -> dict:
    anterior = json.loads(arquivo.read_text(encoding="utf-8"))  # mantém a hora e a situação da última coleta
    return historico.publicar(arquivo, historico.carregar(pasta), anterior["sources"],
                              datetime.fromisoformat(anterior["updatedAt"]))


if __name__ == "__main__":
    print(f"{republicar()['count']} notícias no painel.")

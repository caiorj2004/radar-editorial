"""Coleta as notícias e atualiza o histórico e o painel. Uso: python coletar.py"""

import sys

from radar.coleta import coletar

if __name__ == "__main__":
    try:
        coletar()
    except RuntimeError as erro:
        sys.exit(str(erro))

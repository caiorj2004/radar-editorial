"""
Abre o painel no computador. Uso: python servidor.py [--sem-coleta]
O botão Atualizar do painel chama /api/coletar, que roda a coleta na hora.
"""

import json
import sys
import threading
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from radar.coleta import RAIZ, coletar

PORTA = 8000
trava = threading.Lock()  # uma coleta por vez


class Painel(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(RAIZ / "site"), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_POST(self):
        if self.path != "/api/coletar":
            self.send_error(404)
            return
        try:
            with trava:
                codigo, corpo = 200, coletar()
        except Exception as erro:
            codigo, corpo = 500, {"error": str(erro)}
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if "--sem-coleta" not in sys.argv:
        print("Coletando notícias...")
        try:
            coletar()
        except RuntimeError as erro:
            print(erro)
    servidor = ThreadingHTTPServer(("127.0.0.1", PORTA), Painel)
    endereco = f"http://127.0.0.1:{PORTA}/"
    print(f"Painel em {endereco} (Ctrl+C para encerrar)")
    threading.Timer(1, webbrowser.open, [endereco]).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("Encerrado.")

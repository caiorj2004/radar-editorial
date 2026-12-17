"""
Página para conferir à mão 30 resumos. Uso: python conferir_resumos.py
Não mostra a decisão do juiz. Cada resposta é gravada na hora em avaliacao/resumos_revisados.jsonl.
"""

import json
import threading
import webbrowser
from datetime import datetime
from http.server import ThreadingHTTPServer

from avaliar_resumos import JUIZ, REVISADOS, carregar_resumos, versao
from radar import juiz
from radar.coleta import BRT
from radar.historico import _gravar
from rotular import PASTA, Pagina, ler, trava

PORTA = 8002


def escolhidos() -> list[dict]:
    por_id = {x["id"]: x for x in carregar_resumos()}
    return [por_id[i] for i in juiz.sortear_para_conferir(json.loads(JUIZ.read_text(encoding="utf-8"))["items"]) if i in por_id]


def gravar(pedido: dict, resumos: list[dict], arquivo=None) -> None:
    arquivo = arquivo or REVISADOS
    resumo = next((x for x in resumos if x["id"] == pedido.get("id")), None)
    if not resumo or pedido.get("faithful") not in (True, False, None):
        raise ValueError("resposta inválida")
    with trava:
        todos = {r["id"]: r for r in ler(arquivo)}
        todos[resumo["id"]] = {"id": resumo["id"], "faithful": pedido["faithful"], "note": str(pedido.get("note") or "")[:300],
                               "version": versao(resumo["summary"]), "at": datetime.now(BRT).isoformat(timespec="seconds")}
        _gravar(arquivo, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in todos.values()))


class Conferencia(Pagina):
    def do_GET(self):
        if self.path == "/":
            self.responder(200, (PASTA / "conferir_resumos.html").read_bytes(), "text/html")
        elif self.path == "/dados":
            resumos = escolhidos()
            atual = {x["id"]: versao(x["summary"]) for x in resumos}
            feitas = {r["id"]: {"faithful": r["faithful"], "note": r["note"]} for r in ler(REVISADOS)
                      if atual.get(r["id"]) == r["version"]}
            self.json(200, {"resumos": resumos, "feitas": feitas})
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/conferencia":
            self.send_error(404)
            return
        try:
            gravar(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0))), escolhidos())
            self.json(200, {"ok": True})
        except (ValueError, AttributeError) as erro:
            self.json(400, {"error": str(erro)})
        except OSError as erro:
            self.json(500, {"error": f"erro ao gravar o arquivo ({erro})"})


if __name__ == "__main__":
    servidor = ThreadingHTTPServer(("127.0.0.1", PORTA), Conferencia)
    endereco = f"http://127.0.0.1:{PORTA}/"
    print(f"Conferência em {endereco} (Ctrl+C para encerrar; o que já foi salvo fica salvo)")
    threading.Timer(1, webbrowser.open, [endereco]).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("Encerrado.")

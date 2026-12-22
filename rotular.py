"""
Página para rotular a amostra à mão. Uso: python rotular.py
Cada rótulo é gravado na hora em avaliacao/rotulos.jsonl. Pode fechar e continuar depois.
"""

import json
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from radar import taxonomia
from radar.conferencia import conferir
from radar.amostra import ARQUIVO as AMOSTRA
from radar.coleta import BRT
from radar.historico import _gravar

PASTA = AMOSTRA.parent
ROTULOS = PASTA / "rotulos.jsonl"
PORTA = 8001
trava = threading.Lock()

NOMES = {"politica": "Política", "economia": "Economia", "agro": "Agro", "clima": "Clima & Meio Ambiente",
         "cultura": "Cultura", "tecnologia": "Tecnologia", "saude": "Saúde", "educacao": "Educação",
         "ciencia": "Ciência", "esportes": "Esportes", "seguranca": "Segurança Pública",
         "ciberseguranca": "Cibersegurança", "sociedade": "Sociedade"}
SECOES = {"geral": "Notícias gerais", "dados_ia": "Dados, IA, matemática e computação", "games": "Games"}


def ler(arquivo) -> list[dict]:
    if not arquivo.exists():
        return []
    return [json.loads(linha) for linha in arquivo.read_text(encoding="utf-8").splitlines() if linha.strip()]


def ler_rotulos(arquivo=None) -> list[dict]:
    """Rótulos com os nomes de tema atuais."""
    rotulos = ler(arquivo or ROTULOS)
    for r in rotulos:
        for campo in ("theme", "alsoTheme"):
            if r.get(campo) in taxonomia.RENOMEADOS:
                r[campo] = taxonomia.RENOMEADOS[r[campo]]
    return rotulos


def validar(r: dict, ids: set) -> dict:
    """Devolve só os campos aceitos, ou levanta ValueError."""
    if r.get("id") not in ids:
        raise ValueError("notícia fora da amostra")
    if r.get("unknown"):
        return {"id": r["id"], "unknown": True}
    if r.get("theme") not in taxonomia.SECAO_DO_TEMA or r.get("state") not in taxonomia.LOCAIS:
        raise ValueError("tema ou local inválido")
    tambem = r.get("alsoTheme")
    if tambem and (tambem not in taxonomia.SECAO_DO_TEMA or tambem == r["theme"]):
        raise ValueError("segundo tema inválido")
    return {"id": r["id"], "theme": r["theme"], "alsoTheme": tambem or None, "state": r["state"],
            **({"checked": True} if r.get("checked") else {})}


def gravar(rotulo: dict, arquivo=None) -> None:
    arquivo = arquivo or ROTULOS
    with trava:
        todos = {r["id"]: r for r in ler_rotulos(arquivo)}
        todos[rotulo["id"]] = {**rotulo, "at": datetime.now(BRT).isoformat(timespec="seconds")}
        _gravar(arquivo, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in todos.values()))


def dados_da_pagina() -> dict:
    """Não inclui fonte, divisão ajuste/teste nem palpite de modelo, para não influenciar quem rotula."""
    amostra = {n["id"]: n for n in ler(AMOSTRA)}
    return {
        "conferir": {r["id"]: avisos for r in ler_rotulos() if (avisos := conferir(amostra[r["id"]], r))},
        "noticias": [{k: n[k] for k in ("id", "title", "summary", "url")} for n in amostra.values()],
        "rotulos": {r["id"]: {k: v for k, v in r.items() if k not in ("id", "at")} for r in ler_rotulos()},
        "temas": [{"nome": SECOES[s], "temas": [{"tema": t, "rotulo": NOMES.get(t, t), "descricao": d}
                                                for t, d in temas.items()]} for s, temas in taxonomia.TEMAS.items()],
        "ufs": sorted(taxonomia.UFS),
        "regioes": taxonomia.REGIOES,
        "guia": (PASTA / "guia.md").read_text(encoding="utf-8"),
    }


class Pagina(BaseHTTPRequestHandler):
    def responder(self, codigo: int, corpo: bytes, tipo: str):
        self.send_response(codigo)
        self.send_header("Content-Type", f"{tipo}; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def json(self, codigo: int, dados: dict):
        self.responder(codigo, json.dumps(dados, ensure_ascii=False).encode("utf-8"), "application/json")

    def do_GET(self):
        if self.path == "/":
            self.responder(200, (PASTA / "rotular.html").read_bytes(), "text/html")
        elif self.path == "/dados":
            self.json(200, dados_da_pagina())
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/rotulo":
            self.send_error(404)
            return
        try:
            pedido = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            gravar(validar(pedido, {n["id"] for n in ler(AMOSTRA)}))
            self.json(200, {"ok": True})
        except (ValueError, AttributeError) as erro:
            self.json(400, {"error": str(erro)})
        except OSError as erro:
            self.json(500, {"error": f"erro ao gravar o arquivo ({erro})"})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    servidor = ThreadingHTTPServer(("127.0.0.1", PORTA), Pagina)
    endereco = f"http://127.0.0.1:{PORTA}/"
    print(f"Rotulagem em {endereco} (Ctrl+C para encerrar; o que já foi salvo fica salvo)")
    threading.Timer(1, webbrowser.open, [endereco]).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print(f"Encerrado. {len(ler(ROTULOS))} de {len(ler(AMOSTRA))} rotuladas.")

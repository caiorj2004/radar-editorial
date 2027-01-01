"""
Registro do uso real do agente: perguntas, respostas, custo, tempo e votos 👍/👎.

Com DATABASE_URL (Postgres no Neon, secret do app no Streamlit), grava no banco. Sem ela, grava num SQLite local, para testes
e para rodar na própria máquina. As notícias continuam nos JSONL do repositório; aqui fica só o uso.

Privacidade: o visitante é um código anônimo que muda todo dia (hash do IP e do navegador com um sal secreto e a
data). Serve para o limite diário por pessoa e para um voto por resposta, sem guardar IP nem permitir seguir
alguém de um dia para o outro.
"""
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from . import coleta

POR_VISITANTE = 10  # perguntas por pessoa por dia (aprovado pelo Caio em 01/01/2027)
POR_DIA = 100  # perguntas no total por dia: protege o crédito da AWS e a cota da Groq do revisor
GUARDAR_DIAS = 365  # registros mais antigos são apagados pela manutenção
LOCAL = Path(__file__).resolve().parent.parent / "dados" / "registro.sqlite"

TABELAS = [
    """CREATE TABLE IF NOT EXISTS perguntas (
        id {id},
        quando TIMESTAMP NOT NULL,
        dia DATE NOT NULL,
        visitante TEXT NOT NULL,
        pergunta TEXT NOT NULL,
        respondeu BOOLEAN NOT NULL,
        resposta TEXT NOT NULL,
        fontes TEXT NOT NULL,
        sem_noticia TEXT NOT NULL,
        modelo TEXT NOT NULL,
        segundo_redator BOOLEAN NOT NULL,
        tokens INTEGER NOT NULL,
        usd REAL NOT NULL,
        segundos REAL NOT NULL,
        versao TEXT NOT NULL,
        erro TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS perguntas_dia ON perguntas (dia, visitante)",
    """CREATE TABLE IF NOT EXISTS votos (
        pergunta_id INTEGER NOT NULL REFERENCES perguntas(id) ON DELETE CASCADE,
        visitante TEXT NOT NULL,
        voto SMALLINT NOT NULL,
        quando TIMESTAMP NOT NULL,
        PRIMARY KEY (pergunta_id, visitante))""",
]


def visitante(ip: str, navegador: str, sal: str, dia: str) -> str:
    """Código anônimo do visitante, válido só neste dia."""
    return hashlib.sha256(f"{sal}|{dia}|{ip}|{navegador}".encode("utf-8")).hexdigest()[:16]


def hoje() -> str:
    return datetime.now(coleta.BRT).date().isoformat()


class Registro:
    def __init__(self, url: str | None = None, local: Path = LOCAL):
        url = url if url is not None else os.environ.get("DATABASE_URL", "")
        self.url = url
        if url:
            self.conexao = self._conectar()
            self.marca, chave = "%s", "BIGSERIAL PRIMARY KEY"
        else:
            local.parent.mkdir(parents=True, exist_ok=True)
            self.conexao = sqlite3.connect(local, check_same_thread=False, isolation_level=None)
            self.conexao.execute("PRAGMA foreign_keys = ON")
            self.marca, chave = "?", "INTEGER PRIMARY KEY AUTOINCREMENT"
        self.postgres = bool(url)
        for sql in TABELAS:
            self._executar(sql.format(id=chave))

    def _conectar(self):
        import psycopg
        return psycopg.connect(self.url, autocommit=True, connect_timeout=15)

    def _executar(self, sql: str, valores: tuple = ()):
        sql = sql.replace("?", self.marca)
        if not self.postgres:
            return self.conexao.execute(sql, valores).fetchall()
        import psycopg
        for tentativa in range(2):
            try:
                with self.conexao.cursor() as cursor:
                    cursor.execute(sql, valores)
                    return cursor.fetchall() if cursor.description else []
            except (psycopg.OperationalError, psycopg.InterfaceError):
                # O Neon desliga o banco parado e derruba a conexão: reconecta uma vez e repete.
                if tentativa:
                    raise
                self.conexao = self._conectar()

    def usadas(self, quem: str, dia: str | None = None) -> tuple[int, int]:
        """(perguntas deste visitante hoje, perguntas de todos hoje)."""
        dia = dia or hoje()
        linha = self._executar("SELECT COUNT(*), COALESCE(SUM(CASE WHEN visitante = ? THEN 1 ELSE 0 END), 0) "
                               "FROM perguntas WHERE dia = ?", (quem, dia))[0]
        return int(linha[1]), int(linha[0])

    def limite(self, quem: str) -> str:
        """Mensagem de limite atingido, ou "" se ainda pode perguntar."""
        minhas, todas = self.usadas(quem)
        if minhas >= POR_VISITANTE:
            return f"Você já fez {POR_VISITANTE} perguntas hoje, o limite diário desta versão de teste. Volte amanhã."
        if todas >= POR_DIA:
            return "O Radar atingiu o limite de perguntas de hoje. Volte amanhã."
        return ""

    def registrar(self, quem: str, pergunta: str, r: dict | None, segundos: float, versao: str, erro: str = "") -> int:
        r = r or {"respondeu": False, "frases": [], "noticias": [], "uso": {}}
        citadas = list(dict.fromkeys(i for f in r["frases"] for i in f["fontes"]))
        fontes = [{"titulo": r["noticias"][i - 1]["title"], "url": r["noticias"][i - 1].get("url", ""),
                   "fonte": r["noticias"][i - 1]["source"]} for i in citadas]
        uso = r.get("uso", {})
        valores = (datetime.now(coleta.BRT).replace(tzinfo=None), hoje(), quem, pergunta, bool(r["respondeu"]),
                   " ".join(f["texto"] for f in r["frases"]), json.dumps(fontes, ensure_ascii=False),
                   json.dumps(r.get("sem_noticia", []), ensure_ascii=False), uso.get("modelo", ""),
                   bool(uso.get("segundo_redator")), int(uso.get("tokens", 0) + uso.get("tokens_revisor", 0)),
                   float(uso.get("usd", 0)), round(segundos, 2), versao, erro[:500])
        sql = ("INSERT INTO perguntas (quando, dia, visitante, pergunta, respondeu, resposta, fontes, sem_noticia, modelo, "
               "segundo_redator, tokens, usd, segundos, versao, erro) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
        if self.postgres:
            return int(self._executar(sql + " RETURNING id", valores)[0][0])
        self._executar(sql, valores)
        return int(self._executar("SELECT last_insert_rowid()")[0][0])

    def votar(self, pergunta_id: int, quem: str, voto: int) -> None:
        """Um voto por visitante e resposta; votar de novo troca o voto."""
        self._executar("INSERT INTO votos (pergunta_id, visitante, voto, quando) VALUES (?, ?, ?, ?) "
                       "ON CONFLICT (pergunta_id, visitante) DO UPDATE SET voto = excluded.voto, quando = excluded.quando",
                       (pergunta_id, quem, 1 if voto > 0 else -1, datetime.now(coleta.BRT).replace(tzinfo=None)))

    def resumo(self, dias: int = 30) -> list[dict]:
        """Uso por dia, para a página de rastreamento."""
        desde = (datetime.now(coleta.BRT).date() - timedelta(days=dias)).isoformat()
        linhas = self._executar(
            "SELECT p.dia, COUNT(*), SUM(CASE WHEN p.respondeu THEN 1 ELSE 0 END), COUNT(DISTINCT p.visitante), "
            "SUM(p.usd), AVG(p.segundos), SUM(CASE WHEN p.erro <> '' THEN 1 ELSE 0 END), "
            "COALESCE(SUM(v.positivos), 0), COALESCE(SUM(v.negativos), 0) FROM perguntas p LEFT JOIN "
            "(SELECT pergunta_id, SUM(CASE WHEN voto > 0 THEN 1 ELSE 0 END) AS positivos, "
            "SUM(CASE WHEN voto < 0 THEN 1 ELSE 0 END) AS negativos FROM votos GROUP BY pergunta_id) v "
            "ON v.pergunta_id = p.id WHERE p.dia >= ? GROUP BY p.dia ORDER BY p.dia", (desde,))
        return [{"dia": str(d), "perguntas": int(n), "respondidas": int(resp or 0), "visitantes": int(vis),
                 "usd": round(float(usd or 0), 4), "segundos": round(float(seg or 0), 1), "erros": int(err or 0),
                 "positivos": int(pos), "negativos": int(neg)}
                for d, n, resp, vis, usd, seg, err, pos, neg in linhas]

    def manter(self, dias: int = GUARDAR_DIAS) -> int:
        """Apaga registros com mais de `dias` dias (os votos vão junto). Devolve quantas perguntas saíram."""
        limite = (datetime.now(coleta.BRT).date() - timedelta(days=dias)).isoformat()
        antes = int(self._executar("SELECT COUNT(*) FROM perguntas WHERE dia < ?", (limite,))[0][0])
        self._executar("DELETE FROM perguntas WHERE dia < ?", (limite,))
        return antes

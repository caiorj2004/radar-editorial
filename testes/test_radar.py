import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from radar import classificacao as cl
from radar import coleta, fontes, historico

AGORA = datetime(2026, 12, 15, 16, 0, tzinfo=coleta.BRT)
CFG = {"nome": "T", "fonte": "T", "url": "https://t", "secao": "geral", "tema": None,
       "pais": "Brasil", "local": "Nacional", "limite": 10}


def noticia(titulo="Título qualquer de teste aqui", url="https://a.com/1", data=AGORA, **kw):
    campos = dict(titulo=titulo, resumo="", url=url, data=data, agora=AGORA, fonte="T",
                  secao="geral", tema="politica", pais="Brasil", local="Nacional")
    return coleta.montar(**{**campos, **kw})


def rss(*itens):
    return ("<rss><channel>" + "".join(f"<item>{i}</item>" for i in itens) + "</channel></rss>").encode()


class Classificacao(unittest.TestCase):
    def test_uf(self):
        casos = {
            "Governo de Mato Grosso do Sul anuncia obras": "MS",
            "Produtores de Mato Grosso ampliam área": "MT",
            "Programação de Natal atrai turistas em Curitiba": "PR",
            "Festival começa em Natal": "RN",
            "Seleção celebra vitória na Copa": "Nacional",
            "Vitória da seleção é celebrada": "Nacional",
            "Pesquisa comparável à do ano passado": "Nacional",
            "Massacre é lembrado em ato": "Nacional",
            "Os santos do barroco mineiro": "MG",
            "Acidente em Sorriso (MT) deixa feridos": "MT",
            "Acordo entre Bahia e Ceará": "Nacional",
        }
        for titulo, uf in casos.items():
            with self.subTest(titulo):
                self.assertEqual(cl.detectar_uf(titulo, "", "Nacional"), uf)

    def test_titulo_vale_mais_que_resumo(self):
        self.assertEqual(cl.detectar_uf("Obras em Goiás", "Empresa é de São Paulo, em São Paulo", "Nacional"), "GO")

    def test_tema(self):
        casos = {
            "Pibid abre vagas": "sociedade",
            "Debate acalorado no Senado": "politica",
            "Safra de soja bate recorde": "agro",
            "Inep reaplica Enem": "educacao",
            "Vacinação começa hoje": "saude",
        }
        for titulo, tema in casos.items():
            with self.subTest(titulo):
                self.assertEqual(cl.detectar_tema(titulo, ""), tema)

    def test_fala_de_dados(self):
        self.assertTrue(cl.fala_de_dados("Edital voltado a aplicações de IA na saúde"))
        self.assertFalse(cl.fala_de_dados("Artrópodes gigantes do Carbonífero"))
        self.assertFalse(cl.fala_de_dados("Alegria na economia"))


class Historico(unittest.TestCase):
    def test_id_igual_para_a_mesma_pagina(self):
        a = historico.gerar_id("https://www.site.com/x/?utm_source=rss&id=3#topo")
        self.assertEqual(a, historico.gerar_id("http://site.com/x?id=3"))
        self.assertNotEqual(a, historico.gerar_id("http://site.com/x?id=4"))

    def test_id_estavel_entre_processos(self):
        cmd = "from radar.historico import gerar_id; print(gerar_id('https://a.com/b'))"
        saidas = {subprocess.run([sys.executable, "-c", cmd], capture_output=True, text=True,
                                 cwd=coleta.RAIZ, check=True).stdout for _ in range(2)}
        self.assertEqual(len(saidas), 1)

    def test_duplicatas(self):
        base = {}
        n = historico.juntar(base, [
            noticia("São Paulo fará intervenção em duas linhas de trem", "https://a.com/1"),
            noticia("Sao Paulo fará intervenção em duas linhas de trem.", "https://b.com/9"),
            noticia("Mega-Sena concurso 2801 sorteia prêmio de hoje", "https://a.com/2"),
            noticia("Mega-Sena concurso 2802 sorteia prêmio de hoje", "https://a.com/3"),
        ])
        self.assertEqual(n, 3)

    def test_mesmo_titulo_em_outra_semana_e_outra_noticia(self):
        base = {}
        n = historico.juntar(base, [noticia("Agenda semanal do IBGE"),
                                    noticia("Agenda semanal do IBGE", "https://a.com/2", AGORA - timedelta(days=7))])
        self.assertEqual(n, 2)

    def test_reencontrar_atualiza_titulo_e_mantem_a_data(self):
        base = {}
        historico.juntar(base, [noticia("Título antigo", data=AGORA - timedelta(days=2))])
        self.assertEqual(historico.juntar(base, [noticia("Título corrigido")]), 0)
        item = next(iter(base.values()))
        self.assertEqual(item["title"], "Título corrigido")
        self.assertTrue(item["publishedAt"].startswith("2026-12-13"))

    def test_salvar_e_publicar(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            base = {}
            antiga = noticia("Antiga", "https://a.com/v")
            antiga["publishedAt"] = "2026-10-01T10:00:00-03:00"
            historico.juntar(base, [noticia("Nova"), antiga])
            historico.salvar(pasta, base)
            self.assertEqual({p.name for p in pasta.glob("*.jsonl")}, {"2026-10.jsonl", "2026-12.jsonl"})
            self.assertEqual(historico.carregar(pasta), base)
            dados = historico.publicar(pasta / "n.json", base, [], AGORA)
            self.assertEqual([i["title"] for i in dados["items"]], ["Nova"])


class Coleta(unittest.TestCase):
    def test_feed(self):
        bruto = rss(
            "<title>Obras em Goiás</title><link>https://a.com/1</link>"
            "<subtitle>Resumo &lt;b&gt;curto&lt;/b&gt;</subtitle><description>texto longo</description>"
            "<pubDate>Tue, 15 Dec 2026 14:48:00 -0000</pubDate>",
            "<title>Velha</title><link>https://a.com/2</link><pubDate>Sun, 22 Jul 2018 14:10:49 GMT</pubDate>",
            "<title>Sem link</title>",
            "<title>Link perigoso</title><link>javascript:alert(1)</link>",
            "<title>Sem data</title><link>https://a.com/3</link>",
        )
        itens = coleta.ler_feed(bruto, CFG, AGORA)
        self.assertEqual([i["title"] for i in itens], ["Obras em Goiás", "Sem data"])
        self.assertEqual(itens[0]["summary"], "Resumo curto")
        self.assertEqual(itens[0]["publishedAt"], "2026-12-15T11:48:00-03:00")
        self.assertEqual(itens[0]["state"], "GO")
        self.assertFalse(itens[0]["dateEstimated"])
        self.assertTrue(itens[1]["dateEstimated"])
        self.assertEqual(itens[1]["publishedAt"], "2026-12-15T00:00:00-03:00")

    def test_registra_quem_classificou(self):
        bruto = rss("<title>Safra de soja</title><link>https://a.com/1</link>")
        porchave = coleta.ler_feed(bruto, CFG, AGORA)[0]
        self.assertEqual((porchave["theme"], porchave["classifiedBy"]["theme"]), ("agro", cl.VERSAO))
        da_fonte = coleta.ler_feed(bruto, {**CFG, "tema": "economia"}, AGORA)[0]
        self.assertEqual((da_fonte["theme"], da_fonte["classifiedBy"]["theme"]), ("economia", "fonte"))

    def test_atom(self):
        bruto = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A</title><link href="https://a.com/1"/>'
                 b"<updated>2026-12-15T10:00:00Z</updated></entry></feed>")
        self.assertEqual(coleta.ler_feed(bruto, CFG, AGORA)[0]["publishedAt"], "2026-12-15T07:00:00-03:00")

    def test_fapesp_separa_dados_do_resto(self):
        cfg = next(f for f in fontes.FEEDS if f["nome"] == "Agência FAPESP")
        bruto = rss("<title>Artrópodes gigantes</title><link>https://a.com/1</link>",
                    "<title>IA detecta tumores</title><link>https://a.com/2</link>")
        self.assertEqual([i["section"] for i in coleta.ler_feed(bruto, cfg, AGORA)], ["geral", "dados_ia"])

    def test_resumo_corta_no_fim_da_palavra(self):
        self.assertEqual(coleta.limpar("uma frase comprida", 12), "uma frase…")

    def _coletar(self, tmp, baixar):
        with mock.patch.object(coleta, "baixar", baixar), contextlib.redirect_stdout(io.StringIO()):
            return coleta.coletar(Path(tmp) / "h", Path(tmp) / "n.json")

    def test_fonte_fora_do_ar_nao_derruba_as_outras(self):
        def baixar(url):
            if "g1.globo.com" in url:
                return rss("<title>Notícia</title><link>https://a.com/1</link>")
            raise OSError("fora do ar")
        with tempfile.TemporaryDirectory() as tmp:
            dados = self._coletar(tmp, baixar)
            self.assertEqual(dados["count"], 1)
            self.assertEqual(sum(s["ok"] for s in dados["sources"]), 2)

    def test_sem_internet_mantem_os_dados(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "n.json").write_text("anterior")
            with self.assertRaises(RuntimeError):
                self._coletar(tmp, mock.Mock(side_effect=OSError("sem rede")))
            self.assertEqual((Path(tmp) / "n.json").read_text(), "anterior")


if __name__ == "__main__":
    unittest.main()

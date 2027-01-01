import contextlib
import gzip
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from radar import amostra as amostra_mod
from radar import classificacao as cl
import avaliar
import avaliar_agente
import avaliar_busca
import avaliar_prompt
import avaliar_resumos
import conferir_resumos
import rotular
import testar_juiz
from radar import agente, amostra, bedrock, busca, coleta, conferencia, cotacoes, dicionario, fontes, historico, juiz, llm, metricas, rastreamento, registro, republicar, supervisionado, taxonomia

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
            "Campeonato de vôlei começa amanhã": "esportes",
            "Quadrilha é presa por assalto a banco": "seguranca",
            "Tráfego aéreo é normalizado": "sociedade",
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


class Painel(unittest.TestCase):
    def test_arquivos_do_aplicativo_existem_e_nada_vem_de_fora(self):
        site = coleta.RAIZ / "site"
        html = (site / "index.html").read_text(encoding="utf-8")
        locais = re.findall(r'(?:src|href)="((?!https?:|#)[^"$]+)"', html)
        manifesto = json.loads((site / "manifest.webmanifest").read_text(encoding="utf-8"))
        locais += [i["src"] for i in manifesto["icons"]]
        essenciais = re.search(r"ESSENCIAIS = (\[.*?\])", (site / "sw.js").read_text(encoding="utf-8")).group(1)
        locais += [x for x in json.loads(essenciais.replace("'", '"')) if x != "./"]
        for arq in locais:
            self.assertTrue((site / arq).exists(), arq)
        self.assertNotRegex(html, r'<(?:script|link)[^>]+(?:src|href)="https?:')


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

    def test_baixar_descomprime_gzip_nao_pedido(self):
        class Resposta(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False
        for corpo in (gzip.compress(b"<rss/>"), b"<rss/>"):
            with mock.patch("urllib.request.urlopen", return_value=Resposta(corpo)):
                self.assertEqual(coleta.baixar("https://x.com/rss"), b"<rss/>")

    def test_feed_fora_de_ordem_e_com_caractere_de_controle(self):
        def item(t, dia):
            return f"<item><title>{t}</title><link>https://f.com/{t}</link><description>a\x03b</description><pubDate>{dia} Dec 2026 10:00:00 -0300</pubDate></item>"
        xml = "<rss><channel>" + item("velha", "Mon, 14") + item("nova", "Fri, 18") + item("media", "Wed, 16") + "</channel></rss>"
        cfg = {**next(f for f in fontes.FEEDS if f["nome"] == "G1 Mundo"), "limite": 2}
        itens = coleta.ler_feed(xml.encode(), cfg, AGORA)
        self.assertEqual([n["title"] for n in itens], ["nova", "media"])
        self.assertEqual(itens[0]["summary"], "ab")

    def test_categoria_da_fonte_filtra(self):
        def item(t, c):
            return f"<item><title>{t}</title><link>https://o.com/{t}</link>{c}</item>"
        xml = "<rss><channel>" + item("novo", "<category>Release</category>") + item("cliente", "") + item("caso", "<category>Startup</category>") + item("anuncio", "<category>Release</category><category>sponsored</category>") + "</channel></rss>"
        cfg = next(f for f in fontes.FEEDS if f["nome"] == "OpenAI")
        itens = coleta.ler_feed(xml.encode(), cfg, AGORA)
        self.assertEqual([(n["title"], n["source"]) for n in itens], [("novo", "OpenAI (empresa)")])

    def test_fapesp_separa_dados_do_resto(self):
        cfg = next(f for f in fontes.FEEDS if f["nome"] == "Agência FAPESP")
        bruto = rss("<title>Artrópodes gigantes</title><link>https://a.com/1</link>",
                    "<title>IA detecta tumores</title><link>https://a.com/2</link>")
        self.assertEqual([i["section"] for i in coleta.ler_feed(bruto, cfg, AGORA)], ["geral", "dados_ia"])

    def test_resumo_corta_no_fim_da_palavra(self):
        self.assertEqual(coleta.limpar("uma frase comprida", 12), "uma frase…")

    def _coletar(self, tmp, baixar):
        sem_chave = mock.patch.object(llm, "ler_chave", return_value="")
        with sem_chave, mock.patch.object(coleta, "baixar", baixar), contextlib.redirect_stdout(io.StringIO()):
            return coleta.coletar(Path(tmp) / "h", Path(tmp) / "n.json")

    def test_fonte_fora_do_ar_nao_derruba_as_outras(self):
        def baixar(url):
            if "g1.globo.com" in url:
                return rss("<title>Notícia</title><link>https://a.com/1</link>")
            raise OSError("fora do ar")
        with tempfile.TemporaryDirectory() as tmp:
            dados = self._coletar(tmp, baixar)
            self.assertEqual(dados["count"], 1)
            do_g1 = sum("g1.globo.com" in f["url"] for f in fontes.FEEDS)
            self.assertEqual(sum(s["ok"] for s in dados["sources"]), do_g1)

    def test_sem_internet_mantem_os_dados(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "n.json").write_text("anterior")
            with self.assertRaises(RuntimeError):
                self._coletar(tmp, mock.Mock(side_effect=OSError("sem rede")))
            self.assertEqual((Path(tmp) / "n.json").read_text(), "anterior")


def resposta(*itens, fim="stop"):
    return {"choices": [{"finish_reason": fim, "message": {"content": json.dumps({"noticias": list(itens)})}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "total_time": 0.1}}


def item(n, tema="geral/saude", local="SP", resumo="Resumo da IA."):
    return {"n": n, "tema": tema, "local": local, "resumo": resumo}


class Llm(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registro = Path(self.tmp.name) / "chamadas.jsonl"
        self.base = {}
        for i in range(3):
            n = noticia(f"Notícia {i}", f"https://a.com/{i}", AGORA - timedelta(hours=i), resumo="Trecho da fonte.")
            self.base[n["id"]] = n

    def classificar(self, **chamar):
        with mock.patch.object(llm, "ler_chave", return_value="x"), mock.patch.object(llm.time, "sleep"), \
                mock.patch.object(llm, "chamar", **chamar) as chamada, contextlib.redirect_stdout(io.StringIO()):
            return llm.classificar(self.base, AGORA, registro=self.registro), chamada

    def test_guarda_ao_lado_da_classificacao_original(self):
        feitas, _ = self.classificar(return_value=resposta(item(0), item(1), item(2)))
        self.assertEqual(feitas, 3)
        n = next(iter(self.base.values()))
        self.assertEqual((n["theme"], n["summary"]), ("politica", "Trecho da fonte."))
        self.assertEqual((n["llm"]["theme"], n["llm"]["prompt"]), ("saude", llm.PROMPT))
        self.assertTrue(json.loads(self.registro.read_text(encoding="utf-8"))["ok"])

    def test_nao_reclassifica(self):
        self.classificar(return_value=resposta(item(0), item(1), item(2)))
        feitas, chamada = self.classificar(return_value=resposta())
        self.assertEqual(feitas, 0)
        chamada.assert_not_called()

    def test_lista_de_temas_nova_reclassifica_e_a_amostra_vem_primeiro(self):
        self.classificar(return_value=resposta(item(0), item(1), item(2)))
        antigas = list(self.base.values())
        for n in antigas:
            n["llm"]["taxonomy"] = 2  # a lista 3 mudou tudo
        nova = noticia("Nova", "https://a.com/nova", AGORA - timedelta(days=9))
        self.base[nova["id"]] = nova
        arq = Path(self.tmp.name) / "amostra.jsonl"
        arq.write_text(json.dumps({"id": antigas[2]["id"]}) + "\n", encoding="utf-8")
        with mock.patch.object(llm, "AMOSTRA", arq):
            self.assertEqual(llm.ordenar_pendentes(self.base), [antigas[2], nova, antigas[0], antigas[1]])

    def test_tema_novo_refaz_so_as_noticias_do_assunto(self):
        self.classificar(return_value=resposta(item(0), item(1), item(2)))
        antigas = list(self.base.values())
        for n in antigas:
            n["llm"]["taxonomy"] = 3
        antigas[1]["title"] = "Ataque hacker expõe dados de clientes"
        with mock.patch.object(llm, "AMOSTRA", Path(self.tmp.name) / "nenhuma.jsonl"):
            self.assertEqual(llm.ordenar_pendentes(self.base), [antigas[1]])
        self.assertTrue(taxonomia.afetada({"title": "Gol informa vazamento de dados de clientes"}, 3))
        self.assertFalse(taxonomia.afetada({"title": "Flamengo vence o Vasco"}, 3))
        self.assertTrue(taxonomia.afetada({"title": "Flamengo vence o Vasco"}, None))

    def test_limite_diario_conta_so_as_ultimas_24_horas(self):
        def registrar(*horas):
            self.registro.write_text("".join(json.dumps({"at": (AGORA - timedelta(hours=h)).isoformat(), "tokensIn": 3000, "tokensOut": 1000})
                                              + "\n" for h in horas),
                                     encoding="utf-8")
            return llm.lotes_disponiveis(self.registro, AGORA)
        self.assertEqual(llm.lotes_disponiveis(self.registro, AGORA), llm.LOTES_POR_EXECUCAO)
        self.assertEqual(registrar(*[30] * 200), llm.LOTES_POR_EXECUCAO)
        cabem = llm.TOKENS_DA_COLETA_POR_DIA // 4000
        self.assertEqual(registrar(*[2] * (cabem - 3)), 3)
        self.assertEqual(registrar(*[2] * (cabem + 5)), 0)
        feitas, chamada = self.classificar(return_value=resposta(item(0)))
        self.assertEqual(feitas, 0)
        chamada.assert_not_called()

    def test_prompt_novo_refaz_so_a_amostra(self):
        self.classificar(return_value=resposta(item(0), item(1), item(2)))
        ids = list(self.base)
        arq = Path(self.tmp.name) / "amostra.jsonl"
        arq.write_text("".join(json.dumps({"id": i, "split": s}) + "\n" for i, s in ((ids[0], "teste"), (ids[2], "ajuste"))),
                       encoding="utf-8")
        with mock.patch.object(llm, "AMOSTRA", arq):
            self.assertEqual(llm.ordenar_pendentes(self.base), [])
            with mock.patch.object(llm, "PROMPT", "classificacao-nova"):
                self.assertEqual([n["id"] for n in llm.ordenar_pendentes(self.base)], [ids[2], ids[0]])

    def test_resposta_parcial_ou_invalida_fica_pendente(self):
        feitas, _ = self.classificar(return_value=resposta(
            item(0), item(0, tema="geral/agro"), item(1, tema="inventado"), item(99), item(2, local="Lisboa")))
        self.assertEqual(feitas, 1)
        self.assertEqual([n["llm"]["theme"] for n in self.base.values() if "llm" in n], ["saude"])

    def test_resposta_cortada_ou_limite_nao_derruba_a_coleta(self):
        self.assertEqual(self.classificar(return_value=resposta(item(0), fim="length"))[0], 0)
        self.assertEqual(self.classificar(side_effect=llm.LimiteAtingido("cota"))[0], 0)
        self.assertEqual(self.registro.read_text(encoding="utf-8").count('"ok": false'), 2)

    def test_sem_trecho_nao_ha_resumo(self):
        hn = noticia("LLM", "https://a.com/hn", fonte="Hacker News", resumo="Em discussão (30 pontos).")
        self.base = {hn["id"]: hn}
        self.classificar(return_value=resposta(item(0, tema="dados_ia/IA & LLMs", local="Internacional", resumo="inventado")))
        self.assertEqual(hn["llm"]["summary"], "")
        pedido = json.loads(llm.montar_pedido([hn])["messages"][1]["content"])
        self.assertEqual(pedido[0]["trecho"], "")

    def test_painel_mostra_o_llm(self):
        self.classificar(return_value=resposta(item(0, tema="games/Indústria", local="Internacional")))
        n = historico.para_o_painel(next(iter(self.base.values())))
        self.assertEqual((n["section"], n["country"], n["summary"], n["summaryBy"]),
                         ("games", "Global", "Resumo da IA.", "llm"))
        self.assertNotIn("llm", n)

    def test_painel_publico_nao_mostra_o_trecho_da_fonte(self):
        n = noticia(resumo="Trecho da fonte.")
        self.assertEqual(historico.para_o_painel(n)["summary"], "")
        self.assertEqual(n["summary"], "Trecho da fonte.")  # o histórico não muda
        hn = noticia(resumo="Em discussão (30 pontos).", fonte="Hacker News")
        self.assertEqual(historico.para_o_painel(hn)["summary"], "Em discussão (30 pontos).")

    def test_republicar_mantem_a_hora_da_coleta(self):
        pasta = Path(self.tmp.name)
        historico.salvar(pasta / "h", self.base)
        historico.publicar(pasta / "n.json", {}, [{"name": "F", "ok": True, "count": 0}], AGORA)
        dados = republicar.republicar(pasta / "h", pasta / "n.json")
        self.assertEqual((dados["count"], dados["updatedAt"], len(dados["sources"])), (3, AGORA.isoformat(), 1))

    def test_json_invalido_tenta_de_novo_uma_vez(self):
        def erro(*_, **__):
            corpo = io.BytesIO(b'{"error": {"code": "json_validate_failed"}}')
            raise llm.urllib.error.HTTPError(llm.URL, 400, "x", {}, corpo)
        with mock.patch.object(llm.urllib.request, "urlopen", side_effect=erro) as abrir:
            with self.assertRaises(ValueError):
                llm.chamar({"temperature": 0}, "x")
        self.assertEqual([json.loads(c.args[0].data)["temperature"] for c in abrir.call_args_list], [0, 0.3])

    def test_prompt_e_taxonomia(self):
        prompt = llm.montar_prompt()
        self.assertNotIn("{temas}", prompt)
        for rotulo in taxonomia.TEMA_DO_ROTULO:
            self.assertIn(f"- {rotulo}:", prompt)
        self.assertEqual(len(taxonomia.UFS), 27)
        usados = {f["tema"] for f in fontes.FEEDS if f["tema"]} | set(cl.PALAVRAS_TEMA) | {"sociedade"}
        self.assertLessEqual(usados, set(taxonomia.SECAO_DO_TEMA))
        painel = (coleta.RAIZ / "site" / "index.html").read_text(encoding="utf-8")
        for tema in taxonomia.TEMAS["geral"]:
            self.assertIn(f'<option value="{tema}">', painel)


class Rotulagem(unittest.TestCase):
    def test_sorteio_equilibrado_e_repetivel(self):
        base = [noticia(f"N{i}", f"https://a.com/{i}", tema="agro" if i < 80 else "saude") for i in range(100)]
        for n in base[:5]:
            n["llm"] = {"theme": "economia"}
        a = amostra.sortear(base, total=30, ajuste=10)
        self.assertEqual(a, amostra.sortear(list(reversed(base)), total=30, ajuste=10))
        self.assertEqual(len({n["id"] for n in a}), 30)
        self.assertEqual(sum(n["split"] == "ajuste" for n in a), 10)
        saude = {n["id"] for n in base if n["theme"] == "saude"}
        self.assertGreaterEqual(sum(n["id"] in saude for n in a), 10)

    def test_validacao(self):
        certo = {"id": "a", "theme": "agro", "state": "MT", "alsoTheme": "economia", "extra": 1}
        self.assertNotIn("extra", rotular.validar(certo, {"a"}))
        self.assertEqual(rotular.validar({"id": "a", "unknown": True, "theme": "x"}, {"a"}), {"id": "a", "unknown": True})
        for errado in ({"id": "b"}, {"theme": "x"}, {"state": "Lisboa"}, {"alsoTheme": "agro"}):
            with self.assertRaises(ValueError):
                rotular.validar({**certo, **errado}, {"a"})

    def test_corrigir_um_rotulo_nao_duplica(self):
        with tempfile.TemporaryDirectory() as tmp:
            arq = Path(tmp) / "r.jsonl"
            for tema in ("agro", "saude"):
                rotular.gravar({"id": "a", "theme": tema, "alsoTheme": None, "state": "MT"}, arq)
            self.assertEqual([r["theme"] for r in rotular.ler(arq)], ["saude"])

    def test_temas_renomeados_sao_convertidos(self):
        self.assertLessEqual(set(taxonomia.RENOMEADOS.values()), set(taxonomia.SECAO_DO_TEMA))
        self.assertTrue(set(taxonomia.RENOMEADOS).isdisjoint(taxonomia.SECAO_DO_TEMA))
        with tempfile.TemporaryDirectory() as tmp:
            arq = Path(tmp) / "r.jsonl"
            arq.write_text(json.dumps({"id": "a", "theme": "eSports & Brasil", "alsoTheme": "Lançamentos & Remakes",
                                       "state": "Internacional"}) + "\n", encoding="utf-8")
            rotular.gravar({"id": "b", "unknown": True}, arq)
            self.assertEqual((rotular.ler(arq)[0]["theme"], rotular.ler(arq)[0]["alsoTheme"]),
                             ("eSports", "Lançamentos & Atualizações"))
            n = {**noticia(tema="Lançamentos & Remakes"), "llm": {"theme": "eSports & Brasil"}}
            historico.salvar(Path(tmp) / "h", {n["id"]: n})
            lida = historico.carregar(Path(tmp) / "h")[n["id"]]
            self.assertEqual((lida["theme"], lida["llm"]["theme"]), ("Lançamentos & Atualizações", "eSports"))

    def test_conferencia_usa_so_o_guia(self):
        def avisos(titulo, tema, local="Internacional", fonte="Nintendo Life", **extra):
            r = {"theme": tema, "state": local, **extra}
            return [a["sugestao"] for a in conferencia.conferir({"title": titulo, "source": fonte}, r)]
        lanc = "Lançamentos & Atualizações"
        self.assertEqual(avisos("Pragmata Hits Another Sales Milestone", lanc), ["Indústria"])
        self.assertEqual(avisos("Pragmata Hits Another Sales Milestone", lanc, checked=True), [])
        self.assertEqual(avisos("Review: Novo jogo", lanc), [])
        self.assertEqual(avisos("Review: Novo jogo", lanc, "Nacional"), ["Internacional"])
        self.assertEqual(avisos("Influenciadora é condenada por furtos", "sociedade", fonte="G1 Cultura"), ["seguranca"])
        self.assertEqual(conferencia.conferir({"title": "x", "source": "y"}, {"unknown": True}), [])

    def test_pagina_nao_revela_palpites(self):
        dados = rotular.dados_da_pagina()
        self.assertTrue(dados["noticias"])
        self.assertEqual(set(dados["noticias"][0]), {"id", "title", "summary", "url"})


class Avaliacao(unittest.TestCase):
    def test_metricas_conferidas_a_mao(self):
        reais, previstos = ["a", "a", "b", "b"], ["a", "b", "b", "c"]
        f1 = metricas.f1_por_tema(reais, previstos)
        self.assertAlmostEqual(f1["a"]["f1"], 2 / 3)  # precisão 1, cobertura 1/2
        self.assertAlmostEqual(f1["b"]["f1"], 1 / 2)  # precisão 1/2, cobertura 1/2
        self.assertAlmostEqual(metricas.f1_macro(reais, previstos), 7 / 12)
        self.assertEqual(metricas.acuracia(reais, previstos), 0.5)
        self.assertEqual(metricas.confusoes(reais, previstos), {"a": {"a": 1, "b": 1}, "b": {"b": 1, "c": 1}})

    def test_tambem_aceito_so_conta_na_acuracia_propria(self):
        rotulos = [{"theme": "agro", "alsoTheme": "economia", "state": "MT"}, {"theme": "saude", "state": "SP"}]
        m = avaliar.medir({"temas": ["economia", "saude"], "locais": ["MT", "RJ"], "custo": {}}, rotulos)
        self.assertEqual((m["accuracy"], m["accuracyAccepted"], m["stateAccuracy"]), (0.5, 1.0, 0.5))

    def test_treino_nunca_ve_o_teste(self):
        base = {}
        for i, (titulo, por) in enumerate([
            ("Safra de soja bate recorde histórico no país", "fonte"),
            ("Vacina contra a dengue chega aos postos", "fonte"),
            ("Vacina contra dengue chega aos postos", "fonte"),  # quase igual à da amostra
            ("Tema decidido por palavra", cl.VERSAO),
            ("Da parte de teste", "fonte"),
            ("Da parte de ajuste", "fonte"),
        ]):
            n = noticia(titulo, f"https://a.com/{i}", tema_por=por)
            base[n["id"]] = n
        ids = list(base)
        amostra_ = [{**base[ids[1]], "split": "teste"}, {**base[ids[4]], "split": "teste"}, {**base[ids[5]], "split": "ajuste"}]
        rotulos = {i: {"theme": "ciencia"} for i in (ids[1], ids[4], ids[5])}
        textos, temas, pesos = supervisionado.montar_treino(base, amostra_, rotulos)
        self.assertEqual([t.split(" ")[0] for t in textos], ["Safra", "Da"])
        self.assertIn("ajuste", textos[1])
        self.assertEqual((temas, pesos), (["politica", "ciencia"], [1, supervisionado.PESO_MANUAL]))

    def test_linha_de_base_usa_as_palavras_de_hoje(self):
        n = noticia("Quadrilha é presa por assalto", tema="sociedade", tema_por="palavras-chave-v1")
        self.assertEqual(avaliar.linha_de_base(n), "seguranca")
        self.assertEqual(avaliar.linha_de_base({**n, "classifiedBy": {"theme": "fonte"}}), "sociedade")

    def test_avisa_quando_falta_rotulo_ou_llm(self):
        n = noticia()
        amostra_ = [{**n, "split": "ajuste"}]
        with self.assertRaisesRegex(ValueError, "Nenhum rótulo"):
            avaliar.avaliar("ajuste", {n["id"]: n}, amostra_, {})
        with self.assertRaisesRegex(ValueError, "não passaram pelo LLM"):
            avaliar.avaliar("ajuste", {n["id"]: n}, amostra_, {n["id"]: {"theme": "agro", "state": "MT"}})

    @unittest.skipUnless(importlib.util.find_spec("sklearn"), "precisa de scikit-learn")
    def test_parte_de_ajuste_nao_e_medida_com_o_proprio_rotulo(self):
        # Rótulos sorteados e textos sem relação com eles: só acerta tudo quem viu a resposta.
        base = {}
        for i in range(40):
            n = noticia(f"palavra{i} termo{i} nome{i}", f"https://a.com/{i}", tema_por=cl.VERSAO)
            base[n["id"]] = n
        amostra_ = [{**n, "split": "ajuste"} for n in base.values()]
        rotulos = {k: {"theme": ("agro", "saude")[(i * 7 % 11) % 2]} for i, k in enumerate(base)}
        previstos = supervisionado.prever(list(base.values()), base, amostra_, rotulos)
        self.assertLess(metricas.acuracia([r["theme"] for r in rotulos.values()], previstos), 0.8)

    @unittest.skipUnless(importlib.util.find_spec("sklearn"), "precisa de scikit-learn")
    def test_avaliacao_completa(self):
        base, amostra_, rotulos = {}, [], {}
        for i in range(40):
            tema, titulo = ("agro", f"Safra de soja {i}") if i % 2 else ("saude", f"Vacina no hospital {i}")
            n = noticia(titulo, f"https://a.com/{i}", tema=tema)
            n["llm"] = {"theme": tema, "state": "SP", "model": llm.MODELO, "prompt": llm.PROMPT}
            base[n["id"]] = n
            if i < 20:
                amostra_.append({**n, "split": "ajuste" if i < 10 else "teste"})
                rotulos[n["id"]] = {"theme": tema, "state": "SP"}
        r = avaliar.avaliar("teste", base, amostra_, rotulos)
        self.assertEqual(r["n"], 10)
        self.assertEqual({m["f1Macro"] for m in r["approaches"].values()}, {1.0})
        texto = avaliar.relatorio(r)
        self.assertIn("sem diferença clara", texto)
        self.assertIn("treinou com 30 notícias", texto)


class Portao(unittest.TestCase):
    def setUp(self):
        self.noticias = [{"id": str(i), "title": f"T{i}", "summary": "x", "source": "G1 Agro"} for i in range(20)]
        self.rotulos = {n["id"]: {"theme": "agro" if i % 2 else "saude", "state": "SP"} for i, n in enumerate(self.noticias)}

    def previsoes(self, erros_tema=0, erros_local=0, digital="a"):
        itens = {i: {"theme": "cultura" if k < erros_tema else r["theme"], "state": "RJ" if k < erros_local else "SP"}
                 for k, (i, r) in enumerate(self.rotulos.items())}
        return {"fingerprint": digital, "model": "m", "prompt": "p", "tokensPerItem": 1, "items": itens}

    def aprovado(self, atual, base):
        return avaliar_prompt.relatorio(atual, base, self.rotulos, self.noticias)

    def test_barra_so_quedas_alem_do_limite(self):
        base = self.previsoes()
        self.assertTrue(self.aprovado(self.previsoes(digital="b"), base)[1])
        self.assertTrue(self.aprovado(self.previsoes(erros_local=1, digital="b"), base)[1])  # queda de 0,05
        self.assertFalse(self.aprovado(self.previsoes(erros_local=2, digital="b"), base)[1])  # queda de 0,10
        texto, ok = self.aprovado(self.previsoes(erros_tema=4, digital="b"), base)
        self.assertFalse(ok)
        self.assertIn("passou a errar (4)", texto)
        self.assertTrue(self.aprovado(base, self.previsoes(erros_tema=4, digital="b"))[1])  # melhorar sempre passa
        self.assertTrue(self.aprovado(base, None)[1])

    def test_impressao_digital_muda_com_prompt_e_modelo(self):
        antes = avaliar_prompt.impressao_digital(self.noticias)
        self.assertEqual(antes, avaliar_prompt.impressao_digital(self.noticias))
        with mock.patch.object(llm, "MODELO", "outro"):
            self.assertNotEqual(antes, avaliar_prompt.impressao_digital(self.noticias))
        with mock.patch.object(llm, "montar_prompt", return_value="outro prompt"):
            self.assertNotEqual(antes, avaliar_prompt.impressao_digital(self.noticias))

    def test_prever_refaz_o_que_faltou_e_nao_aceita_incompleto(self):
        def responder(pedido, _):
            pedidas = json.loads(pedido["messages"][1]["content"])
            return resposta(*(item(n["n"]) for n in pedidas[:ate]))
        com_chave = mock.patch.object(llm, "ler_chave", return_value="x")
        for ate, completa in ((8, True), (2, False)):  # de 10 por lote: 8 fecha na segunda volta, 2 não
            with com_chave, mock.patch.object(llm, "chamar", side_effect=responder):
                if completa:
                    p = avaliar_prompt.prever(self.noticias)
                    self.assertEqual(len(p["items"]), 20)
                    self.assertEqual(p["fingerprint"], avaliar_prompt.impressao_digital(self.noticias))
                else:
                    with self.assertRaisesRegex(RuntimeError, "sem resposta"):
                        avaliar_prompt.prever(self.noticias)
        with com_chave, mock.patch.object(llm, "chamar", side_effect=llm.LimiteAtingido("cota")):
            with self.assertRaisesRegex(RuntimeError, "não concluída"):
                avaliar_prompt.prever(self.noticias)


class Fidelidade(unittest.TestCase):
    def test_checagens_por_codigo(self):
        x = {"title": "Jogo vende 28m", "excerpt": "O estúdio disse nesta terça que o jogo vendeu 28 milhões de cópias em todo o mundo até agora."}
        self.assertEqual(juiz.verificar({**x, "summary": "Vendas chegam a 28 milhões."}), [])
        self.assertIn("30", juiz.verificar({**x, "summary": "Vendas chegam a 30 milhões."})[0])
        self.assertIn("copiadas", juiz.verificar({**x, "summary": x["excerpt"]})[0])
        self.assertIn("45", juiz.verificar({**x, "summary": "palavra " * 46})[0])
        self.assertEqual(juiz.maior_copia("a b x c d e", "a b c d e"), 3)

    def test_juiz_refaz_o_que_faltou(self):
        resumos = [{"id": str(i), "title": "t", "excerpt": "e", "summary": "s"} for i in range(5)]

        def responder(pedido, _):
            pedidos = json.loads(pedido["messages"][1]["content"])
            itens = [{"n": p["n"], "problema": "", "tipo": "nenhum"} for p in pedidos[:3]]
            return {"choices": [{"message": {"content": json.dumps({"itens": itens})}}], "usage": {"total_tokens": 7}}
        with mock.patch.object(llm, "chamar", side_effect=responder), mock.patch.object(juiz.time, "sleep"):
            r = juiz.julgar(resumos, "x")
        self.assertEqual((len(r["items"]), r["tokens"]), (5, 14))

    def test_sorteio_mistura_e_comparacao_corrige_a_proporcao(self):
        decisoes = {str(i): {"type": "invencao" if i < 4 else "nenhum", "problem": ""} for i in range(104)}
        escolhidos = juiz.sortear_para_conferir(decisoes)
        self.assertEqual((len(escolhidos), sum(int(i) < 4 for i in escolhidos)), (30, 4))
        # Dos 4 apontados, 2 têm erro mesmo; dos 26 aprovados, nenhum.
        c = juiz.comparar(decisoes, {i: i not in ("0", "1") for i in escolhidos})
        self.assertEqual((c["certo_infiel"], c["alarme_falso"], c["deixou_passar"]), (2, 2, 0))
        self.assertAlmostEqual(c["taxa_infieis"], 2 / 104)
        self.assertIsNone(juiz.comparar(decisoes, {"0": False})["taxa_infieis"])
        self.assertAlmostEqual(juiz.teto(0, 25, 46), 1 - 0.05 ** (1 / 25), places=6)  # zero erros em 25 não prova zero
        self.assertEqual(juiz.teto(1, 5, 5), 0.2)  # viu todos: não há incerteza

    def test_erros_plantados(self):
        resumos = [{"id": str(i), "title": "t", "excerpt": "e", "summary": f"vendeu {i} milhões"} for i in range(3)]
        erros = [{"id": "0", "kind": "número", "right": "0 milhões", "wrong": "9 milhões", "version": avaliar_resumos.versao("vendeu 0 milhões")},
                 {"id": "1", "kind": "número", "right": "1 milhões", "wrong": "8 milhões", "version": "outra"}]
        trocados, usados = testar_juiz.plantar(resumos, erros)
        self.assertEqual([x["summary"] for x in trocados], ["vendeu 9 milhões", "vendeu 1 milhões", "vendeu 2 milhões"])
        self.assertEqual(usados, erros[:1])
        decisoes = {"0": {"type": "distorcao"}, "1": {"type": "invencao"}, "2": {"type": "nenhum"}}
        self.assertIn("**1 de 1** erros. Dos 2 resumos sem alteração, apontou 1.", testar_juiz.relatorio(decisoes, usados))

    def test_conferencia_perde_validade_se_o_resumo_muda(self):
        resumos = [{"id": "a", "title": "t", "excerpt": "e", "summary": "um"}]
        with tempfile.TemporaryDirectory() as tmp:
            arq = Path(tmp) / "r.jsonl"
            conferir_resumos.gravar({"id": "a", "faithful": False, "note": "x"}, resumos, arq)
            with self.assertRaises(ValueError):
                conferir_resumos.gravar({"id": "b", "faithful": True}, resumos, arq)
            with mock.patch.object(avaliar_resumos, "REVISADOS", arq):
                self.assertEqual(avaliar_resumos.conferidos(resumos, {"a": {}}), {"a": False})
                self.assertEqual(avaliar_resumos.conferidos([{**resumos[0], "summary": "dois"}], {"a": {}}), {})


class TesteBusca(unittest.TestCase):
    def setUp(self):
        self.noticias = [noticia(t, f"https://a.com/{i}", resumo=r) for i, (t, r) in enumerate([
            ("Terremoto na China danifica casas", ""), ("Safra de soja bate recorde", ""),
            ("Hitman reaches 88m players", "Read more"), ("Feira de casas usadas", "")])]
        # Vetores de mentira: cada assunto é um eixo.
        eixos = ("terremoto tremor", "safra colheita", "hitman players jogadores", "feira")
        self.vetorizar = lambda textos: [[sum(p in t.lower() for p in e.split()) + 0.01 for e in eixos] for t in textos]

    def titulos(self, pergunta, metodo, **kw):
        return [n["title"] for n in busca.Busca(self.noticias, self.vetorizar).buscar(pergunta, 1, metodo, **kw)]

    def test_termos(self):
        self.assertEqual(busca.termos("As Eleições DO Pará e os preços"), ["eleicoe", "para", "preco"])

    def test_palavras_e_significado(self):
        self.assertEqual(self.titulos("recorde da soja", "palavras"), ["Safra de soja bate recorde"])
        self.assertEqual(self.titulos("tremor na Ásia", "palavras"), [])
        self.assertEqual(self.titulos("tremor na Ásia", "significado"), ["Terremoto na China danifica casas"])
        self.assertEqual(self.titulos("tremor na Ásia", "hibrida"), ["Terremoto na China danifica casas"])

    def test_palavras_genericas_nao_atrapalham_a_combinacao(self):
        # "casas" aparece na feira, mas é só um pedaço da pergunta.
        self.assertEqual(self.titulos("quantos jogadores compraram casas no hitman", "hibrida"), ["Hitman reaches 88m players"])

    def test_filtro(self):
        self.assertEqual(self.titulos("terremoto", "hibrida", filtro=lambda n: "China" not in n["title"])[0] == "Terremoto na China danifica casas", False)

    def test_medida(self):
        perguntas = [{"id": "a", "question": "x", "relevant": ["1"]}, {"id": "b", "question": "y", "relevant": ["9"]},
                     {"id": "c", "question": "z", "relevant": ["2"]}]
        m = avaliar_busca.medir(perguntas, lambda q: ["1", "2", "3"])
        self.assertAlmostEqual(m["mrr"], (1 + 0.5) / 3)
        self.assertEqual((m["top1"], m["top5"], m["missed"]), (1 / 3, 2 / 3, ["b"]))

    def test_perguntas_apontam_para_noticias_que_existem(self):
        base = {n["id"] for n in avaliar_busca.base_congelada()}
        perguntas = rotular.ler(avaliar_busca.PERGUNTAS)
        self.assertEqual(len({p["id"] for p in perguntas}), len(perguntas))
        for p in perguntas:
            self.assertLessEqual(set(p["relevant"]), base, p["question"])
            self.assertEqual(bool(p["relevant"]), p["kind"] not in ("sem resposta", "real"))


class Agente(unittest.TestCase):
    def setUp(self):
        # Os testes simulam a Groq; o redator de produção (Nova Pro, Bedrock) tem teste próprio.
        modelos = mock.patch.object(agente, "MODELOS", ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"])
        modelos.start()
        self.addCleanup(modelos.stop)
        self.noticias = [noticia(t, f"https://a.com/{i}", AGORA - timedelta(days=d), resumo=r, fonte=f, pais=p, local=l) for i, (t, r, d, f, p, l) in enumerate([
            ("Dólar fecha a R$ 5,10", "Moeda caiu 0,4% na terça.", 1, "Agência Brasil", "Brasil", "Nacional"),
            ("Terremoto na China mata 61", "", 3, "Agência Brasil", "Global", "Internacional"),
            ("Dólar sobe em novembro", "", 20, "Agência Brasil", "Brasil", "Nacional")])]
        self.indice = busca.Busca(self.noticias, lambda ts: [["lar" in t.lower(), "terremoto" in t.lower(), 0.1] for t in ts])

    def b(self, consulta="dólar", **kw):
        return {"consulta": consulta, "secao": "", "local": "", "dias": 31, "ordem": "relevancia", **kw}

    def titulos(self, **kw):
        return [n["title"] for n in agente.consultar(self.indice, self.b(**kw), AGORA)]

    def perguntar(self, *respostas):
        def responder(pedido, *_):
            self.pedidos.append(pedido)
            r = fila.pop(0)
            if isinstance(r, Exception):
                raise r
            return {"choices": [{"message": {"content": json.dumps(r)}}], "usage": {"total_tokens": 100}}
        fila, self.pedidos = list(respostas), []
        with mock.patch.object(llm, "chamar", side_effect=responder):
            return agente.perguntar("preço do dólar?", self.indice, "x", AGORA)

    def test_filtros_de_periodo_local_e_ordem(self):
        self.assertNotIn("Dólar sobe em novembro", self.titulos(dias=7))
        self.assertEqual(self.titulos(consulta="", ordem="recentes")[0], "Dólar fecha a R$ 5,10")
        with mock.patch.object(agente, "POR_FONTE", 1):
            self.assertEqual(len(self.titulos(ordem="recentes")), 1)

    def test_filtro_apertado_demais_e_afrouxado(self):
        self.assertIn("Dólar fecha a R$ 5,10", self.titulos(local="AC"))

    def test_conferencias(self):
        frases = [{"texto": "O dólar fechou a R$ 5,10 [1].", "fontes": [1]}, {"texto": "Caiu 9%.", "fontes": [1]},
                  {"texto": "A moeda é importante.", "fontes": []}, {"texto": "Não encontrei o bitcoin.", "fontes": []},
                  {"texto": "Inventada.", "fontes": [99]}]
        boas, descartadas = agente.conferir(frases, self.noticias)
        self.assertEqual([f["texto"] for f in boas], ["O dólar fechou a R$ 5,10.", "Não encontrei o bitcoin."])
        self.assertEqual(descartadas, 3)

    def test_responde_com_fontes(self):
        r = self.perguntar({"cotacoes": [], "buscas": [self.b(dias=2)]}, {"respondeu": True, "outra_busca": "",
                                                    "frases": [{"texto": "O dólar fechou a R$ 5,10.", "fontes": [1]}]}, {"itens": []})
        self.assertTrue(r["respondeu"] and r["revisado"])
        self.assertIn("](https://a.com/", agente.formatar(r))
        self.assertIn("15/12/2026", self.pedidos[0]["messages"][0]["content"])

    def test_busca_de_novo_uma_vez_e_admite_que_nao_sabe(self):
        nao = {"respondeu": False, "frases": [], "outra_busca": "terremoto"}
        with mock.patch.object(agente, "POR_BUSCA", 1):
            r = self.perguntar({"cotacoes": [], "buscas": [self.b()]}, nao, nao)
        self.assertEqual((len(self.pedidos), len(r["buscas"])), (3, 3))
        self.assertIn("Terremoto na China mata 61", [n["title"] for n in r["noticias"]])
        self.assertEqual(r["buscas"][0], agente.sem_filtros("preço do dólar?"))
        self.assertEqual(agente.formatar(r), agente.SEM_RESPOSTA)

    def test_usa_o_modelo_reserva_quando_a_cota_acaba(self):
        fim = llm.LimiteAtingido("cota")
        r = self.perguntar(fim, {"cotacoes": [], "buscas": [self.b()]}, {"respondeu": False, "frases": [], "outra_busca": ""})
        self.assertEqual([p["model"] for p in self.pedidos], [agente.MODELOS[0], agente.MODELOS[1], agente.MODELOS[0]])
        self.assertFalse(r["respondeu"])
        with self.assertRaises(llm.LimiteAtingido):
            self.perguntar(fim, fim)

    def test_cotacao_entra_como_fonte_citavel(self):
        dolar = cotacoes.ler_dolar(json.dumps({"value": [
            {"cotacaoCompra": 5.725, "cotacaoVenda": 5.7256, "dataHoraCotacao": "2026-12-17 13:10:25.413193"},
            {"cotacaoCompra": 5.7685, "cotacaoVenda": 5.7691, "dataHoraCotacao": "2026-12-16 13:10:05.138644"}]}).encode())
        self.assertEqual(dolar["title"], "Dólar a R$ 5,7256")
        self.assertIn("Queda de 0,75% em relação a 16/12/2026", dolar["summary"])
        with mock.patch.object(cotacoes, "consultar", return_value=[dolar]):
            r = self.perguntar({"cotacoes": ["dolar"], "buscas": []}, {"respondeu": True, "outra_busca": "", "frases": [
                {"texto": "O dólar fechou a R$ 5,7256 em 17/12/2026.", "fontes": [1]}, {"texto": "Ontem, a R$ 6,10.", "fontes": [1]}]}, {"itens": []})
        self.assertEqual((len(r["frases"]), r["descartadas"], len(r["noticias"])), (1, 1, 1))
        self.assertIn("Banco Central, 17/12/2026", agente.formatar(r))

    def test_bitcoin_e_api_fora_do_ar(self):
        b = cotacoes.ler_bitcoin(b'{"bitcoin":{"brl":255570,"brl_24h_change":-1.13,"usd":45111,"usd_24h_change":0.5,"last_updated_at":1797559538}}')
        self.assertIn("R$ 255.570 ou US$ 45.111. Queda de 1,13%", b["summary"])
        quebrada = mock.Mock(side_effect=OSError("fora"))
        with mock.patch.dict(cotacoes.FONTES, {"dolar": quebrada, "bitcoin": lambda: b}), mock.patch.dict(cotacoes._guardadas, clear=True), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cotacoes.consultar(["dolar", "bitcoin", "ouro"]), [b])

    def test_revisor_corrige_corta_e_nao_aceita_numero_novo(self):
        frases = [{"texto": t, "fontes": [1]} for t in ("Certa.", "Caiu ontem.", "Vai subir.", "Subiu muito.")]
        itens = [{"n": 0, "tipo": "nenhum", "problema": "", "corrigida": ""}, {"n": 1, "tipo": "distorcao", "problema": "x", "corrigida": "Caiu na terça."},
                 {"n": 2, "tipo": "invencao", "problema": "x", "corrigida": ""}, {"n": 3, "tipo": "invencao", "problema": "x", "corrigida": "Subiu 99%."}]
        plano = {"cotacoes": [], "buscas": [self.b()]}
        resposta = {"respondeu": True, "outra_busca": "", "frases": [{"texto": "Sem dados do euro.", "fontes": []}, *frases]}
        r = self.perguntar(plano, resposta, {"itens": itens})
        self.assertEqual([f["texto"] for f in r["frases"]], ["Sem dados do euro.", "Certa.", "Caiu na terça."])
        self.assertEqual([m["depois"] for m in r["revisao"]], ["Caiu na terça.", "", ""])
        self.assertEqual(self.pedidos[2]["model"], agente.REVISORES[0])
        fim = llm.LimiteAtingido("cota")
        r = self.perguntar(plano, resposta, fim, fim)
        self.assertEqual((r["respondeu"], r["revisado"], len(r["frases"])), (True, False, 5))

    def test_modelo_do_bedrock(self):
        plano = {"cotacoes": [], "buscas": [self.b()]}
        resposta = {"respondeu": True, "outra_busca": "", "frases": [{"texto": "Fechou a R$ 5,10.", "fontes": [1]}]}
        revisao = {"itens": [{"n": 0, "tipo": "nenhum", "problema": "", "corrigida": ""}]}
        with mock.patch.object(agente, "REVISORES", ["bedrock/nova", "openai/gpt-oss-120b"]), \
                mock.patch.object(bedrock, "pedir", return_value=(revisao, 50)) as nova:
            r = self.perguntar(plano, resposta)
        self.assertEqual((r["uso"]["revisor"], r["uso"]["tokens_revisor"]), ("bedrock/nova", 50))
        self.assertEqual(nova.call_args.args[0], "bedrock/nova")
        # Sem acesso à AWS, o próximo modelo assume.
        with mock.patch.object(agente, "REVISORES", ["bedrock/nova", "openai/gpt-oss-120b"]), \
                mock.patch.object(bedrock, "pedir", side_effect=bedrock.SemAcesso("sem chave")):
            r = self.perguntar(plano, resposta, revisao)
        self.assertEqual(r["uso"]["revisor"], "openai/gpt-oss-120b")

    def test_segundo_revisor_soma_os_apontamentos(self):
        plano = {"cotacoes": [], "buscas": [self.b()]}
        frases = [{"texto": t, "fontes": [1]} for t in ("Certa.", "Ordenou o recolhimento.", "Demitiu o diretor.")]
        resposta = {"respondeu": True, "outra_busca": "", "frases": frases}
        nada = {"n": 0, "tipo": "nenhum", "problema": "", "corrigida": ""}
        groq = {"itens": [nada, {"n": 1, "tipo": "distorcao", "problema": "verbo", "corrigida": "Informou o recolhimento."}]}
        nova = {"itens": [nada, {"n": 2, "tipo": "distorcao", "problema": "certeza", "corrigida": "Teria demitido o diretor."},
                          {"n": 1, "tipo": "distorcao", "problema": "x", "corrigida": "Outra versão."}]}
        with mock.patch.object(bedrock, "disponivel", return_value=True), \
                mock.patch.object(bedrock, "pedir", return_value=(nova, 40)), mock.patch.object(agente, "SEGUNDO_REVISOR", agente.NOVA_PRO):
            r = self.perguntar(plano, resposta, groq)
        # Vale a correção do primeiro quando os dois apontam a mesma frase.
        self.assertEqual([f["texto"] for f in r["frases"]], ["Certa.", "Informou o recolhimento.", "Teria demitido o diretor."])
        self.assertEqual((r["uso"]["revisor"], r["uso"]["tokens_revisor"]), (f"openai/gpt-oss-120b + {agente.NOVA_PRO}", 140))
        # Sem a AWS, fica só o primeiro.
        with mock.patch.object(bedrock, "disponivel", return_value=False):
            r = self.perguntar(plano, resposta, groq)
        self.assertEqual(r["uso"]["revisor"], "openai/gpt-oss-120b")
        # Se o segundo falha, vale a revisão do primeiro.
        with mock.patch.object(bedrock, "disponivel", return_value=True), mock.patch.object(agente, "SEGUNDO_REVISOR", agente.NOVA_PRO), \
                mock.patch.object(bedrock, "pedir", side_effect=bedrock.SemAcesso("x")):
            r = self.perguntar(plano, resposta, groq)
        self.assertEqual(len(r["revisao"]), 1)

    def test_avisa_nome_que_nenhuma_noticia_cita(self):
        base = [{"id": str(i), "title": t, "summary": "", "source": "X", "publishedAt": "2026-12-20T10:00:00-03:00"}
                for i, t in enumerate(["Vazamento expõe dados de jogadores de EVE Online",
                                       "Nova recompilação de Zelda para PC", "GTA 6 adiado de novo"])]
        indice = busca.Busca(base)
        faltam = agente.sem_noticia("últimas do cyberleek e vazamentos AAA?", indice, base[:1], [])
        self.assertIn("cyberleek", faltam)
        self.assertNotIn("vazamentos", faltam)  # forma da palavra que a notícia traz
        self.assertEqual(agente.sem_noticia("e as recompilações?", indice, base[1:2], []), [])
        self.assertEqual(agente.sem_noticia("e o GTA 6?", indice, base[2:], []), [])
        self.assertEqual(agente.sem_noticia("cyberleek", object(), [], []), [])  # índice sem contagem

    def test_nao_diz_que_falta_noticia_que_existe(self):
        frases = [{"texto": "Não há notícia sobre o Skydive.", "fontes": []}, {"texto": "Não há notícia sobre o cyberleek.", "fontes": []},
                  {"texto": "A OpenAI lançou um modelo.", "fontes": [1]}]
        saida, descartadas = agente.sem_falsa_ausencia(frases, 0, ["Skydive"])
        self.assertEqual([f["texto"] for f in saida], ["Não há notícia sobre o cyberleek.", "A OpenAI lançou um modelo."])
        self.assertEqual(descartadas, 1)

    def test_detecta_resposta_em_ingles(self):
        self.assertTrue(agente.em_ingles([{"texto": "Meta employees admitted that AI answers might drive traffic away from publishers and that was bad.", "fontes": [1]}]))
        self.assertFalse(agente.em_ingles([{"texto": "A OpenAI lançou o GPT-6.2 Cyber, com acesso pelo Daybreak Red e testes com a The Verge.", "fontes": [1]}]))

    def noticia(self, titulo, resumo="", fonte="Game Developer"):
        return {"id": titulo[:8], "title": titulo, "summary": resumo, "source": fonte, "publishedAt": "2026-12-16T10:00:00-03:00"}

    def test_garantias_em_codigo(self):
        hn = self.noticia("LLM Memory Calculator", fonte="Hacker News")
        cortada = self.noticia("Humand aposta em IA", "A Humand usa IA para integrar mais de…")
        frases = [{"texto": "Use o LLM Memory Calculator para estimar a memória necessária para rodar um modelo de linguagem.", "fontes": [1]},
                  {"texto": "Saiu o LLM Memory Calculator.", "fontes": [1]},
                  {"texto": "A Humand integra mais de [texto cortado aqui]", "fontes": [2]}]
        saida, descartadas = agente.garantir(frases, [hn, cortada], 0)
        self.assertEqual(([f["texto"] for f in saida], descartadas), (["Saiu o LLM Memory Calculator."], 2))

    def test_segundo_redator_quando_o_primeiro_nao_responde(self):
        plano = {"cotacoes": [], "buscas": [self.b()]}
        nao = {"respondeu": False, "frases": [], "outra_busca": ""}
        sim = {"respondeu": True, "frases": [{"texto": "O dólar fechou a R$ 5,10.", "fontes": [1]}], "outra_busca": ""}
        chamadas = []

        def pedir(sistema, usuario, nome, esquema, chave, espera, uso, modelos, *a):
            chamadas.append((nome, modelos[0]))
            uso["tokens"] = uso.get("tokens", 0) + 10
            return {"buscas": plano, "resposta": nao if modelos[0] == agente.NOVA_PRO else sim}[nome]

        with mock.patch.object(agente, "_pedir", side_effect=pedir):
            r = agente.perguntar("Quanto fechou o dólar?", self.indice, "k", AGORA, modelos=[agente.NOVA_PRO], com_revisor=False)
        self.assertTrue(r["respondeu"])
        self.assertEqual(r["uso"]["segundo_redator"], agente.SEGUNDO_REDATOR)
        self.assertEqual(chamadas[-1], ("resposta", agente.SEGUNDO_REDATOR))
        # O 20b como primeiro redator não chama a si mesmo de novo.
        chamadas.clear()
        with mock.patch.object(agente, "_pedir", side_effect=lambda *a, **k: {"buscas": plano, "resposta": nao}[a[2]]):
            r = agente.perguntar("Quanto fechou o dólar?", self.indice, "k", AGORA, modelos=[agente.SEGUNDO_REDATOR], com_revisor=False)
        self.assertFalse(r["respondeu"])

    def test_corta_texto_corrompido(self):
        self.assertTrue(agente.corrompida("Things agora funciona com o LLMs do tipo LLMs, como o do tipo LLMs e o do tipo LLMs."))
        self.assertTrue(agente.corrompida("Ferramentas do tipo ferramentas."))
        self.assertFalse(agente.corrompida("A OpenAI lançou o Skydive para Windows, e o Skydive já estava no macOS."))
        self.assertFalse(agente.corrompida("O dólar subiu 0,4% e o euro subiu 0,3% na terça."))

    def test_alertas_para_o_revisor(self):
        relato = self.noticia("Moon Active reportedly cutting 200 jobs", "Moon Active is reportedly laying off 200 employees.")
        lei = self.noticia("Escala 5x2: o que muda", "A jornada máxima semanal será reduzida de 44 para 42 horas.")
        stf = self.noticia("STF mantém escala 5x2", "O STF manteve a jornada semanal de 40 horas.")
        self.assertEqual(len(agente.alertas({"texto": "A Moon Active está demitindo 200 funcionários.", "fontes": [1]}, [relato])), 1)
        self.assertEqual(agente.alertas({"texto": "A Moon Active teria demitido 200 funcionários.", "fontes": [1]}, [relato]), [])
        aviso = agente.alertas({"texto": "A jornada máxima semanal cai de 44 para 42 horas.", "fontes": [1]}, [lei, stf])
        self.assertIn("40 hora", aviso[0])
        self.assertEqual(agente.alertas({"texto": "A jornada semanal será de 42 ou 40 horas, segundo as notícias.", "fontes": [1, 2]}, [lei, stf]), [])

    def test_bedrock_completa_campos_obrigatorios(self):
        dados = bedrock.completar({"respondeu": True, "frases": [{"texto": "A."}]}, agente.ESQUEMA_RESPOSTA)
        self.assertEqual((dados["outra_busca"], dados["frases"][0]["fontes"]), ("", []))

    def test_corta_comentario_no_fim_da_frase(self):
        fonte = "The year AI got better, and the backlash got worse."
        self.assertEqual(agente.sem_comentario("A crítica à IA cresceu, refletindo um clima de debate intenso.", fonte),
                         "A crítica à IA cresceu.")
        self.assertEqual(agente.sem_comentario("O dólar subiu, mostrando força.", "O dólar subiu, mostrando força."),
                         "O dólar subiu, mostrando força.")
        self.assertEqual(agente.sem_comentario("A Anthropic lançou modelos, mantendo o preço.", fonte),
                         "A Anthropic lançou modelos, mantendo o preço.")

    def test_bedrock_le_a_ferramenta_e_registra_o_custo(self):
        class Cliente:
            def converse(self, **kw):
                self.kw = kw
                return {"output": {"message": {"content": [{"text": "pensando"}, {"toolUse": {"input": {"ok": 1}}}]}},
                        "usage": {"inputTokens": 1000, "outputTokens": 100}, "stopReason": "tool_use"}
        cli = Cliente()
        with tempfile.TemporaryDirectory() as pasta, mock.patch.object(bedrock, "cliente", return_value=cli), \
                mock.patch.object(bedrock, "REGISTRO", Path(pasta) / "b.jsonl"):
            dados, tokens = bedrock.pedir("bedrock/us.amazon.nova-pro-v1:0", "sis", "usu", "revisao", {"type": "object"})
            linha = json.loads((Path(pasta) / "b.jsonl").read_text(encoding="utf-8"))
        self.assertEqual((dados, tokens, cli.kw["modelId"]), ({"ok": 1}, 1100, "us.amazon.nova-pro-v1:0"))
        self.assertEqual(cli.kw["toolConfig"]["toolChoice"], {"tool": {"name": "revisao"}})
        self.assertAlmostEqual(linha["usd"], 0.00112)

    def test_frase_cortada_sai_do_trecho(self):
        inteira = "O setor de serviços caiu 0,3% em outubro, informou o IBGE nesta quinta-feira. "
        self.assertEqual(agente.sem_frase_cortada(inteira + "Nesta comparação, três das..."), inteira.strip())
        self.assertEqual(agente.sem_frase_cortada("O desafio será fazer com que a tecnologia…"), "O desafio será fazer com que a tecnologia [texto cortado aqui]")
        self.assertEqual(agente.sem_frase_cortada("Texto completo."), "Texto completo.")

    def test_secao_geral_so_vale_sem_assunto(self):
        jogo = {**noticia("Dólar afeta preço de jogos", "https://a.com/j", AGORA, fonte="G"), "section": "games"}
        self.indice = busca.Busca([*self.noticias, jogo], self.indice.vetorizar)
        self.assertIn(jogo["title"], self.titulos(secao="geral"))
        self.assertNotIn(jogo["title"], self.titulos(secao="geral", consulta=""))

    def test_ultimas_noticias_vao_para_as_manchetes(self):
        buscas, listas = agente.planejar("Últimas notícias de impacto no mundo", [self.b("impacto")], [], self.indice, AGORA)
        self.assertEqual([(b["consulta"], b["local"]) for b in buscas], [("", "Internacional")])
        self.assertEqual(listas[0][0]["title"], "Terremoto na China mata 61")
        self.assertFalse(agente.sem_assunto("últimas notícias de futebol"))

    def test_dicionario(self):
        self.assertEqual([v["termos"][0] for v in dicionario.reconhecer("Alguma TRETA de IA?", AGORA)], ["ia", "treta*"])
        self.assertEqual(dicionario.reconhecer("Quem dirigia a empresa?", AGORA), [])
        self.assertEqual(dicionario.reconhecer("lançamentos de 2027", AGORA)[-1]["buscar"], ["2027"])
        self.assertEqual(dicionario.reconhecer("campeão de 2027", AGORA), [])
        ns = [noticia(t, f"https://b.com/{i}", AGORA) for i, t in enumerate(["OpenAI lança modelo", "Musk e Grok são processados", "Protesto na França", "Ai, que dor"])]
        achadas = dicionario.buscar(dicionario.reconhecer("treta de IA", AGORA), ns)
        self.assertEqual([n["title"] for n in achadas], ["Musk e Grok são processados"])
        for v in dicionario.carregar():
            self.assertTrue(v["termos"] and v["significado"] and v["buscar"], v)

    def test_titulo_da_fonte_nao_vira_link(self):
        n = {**self.noticias[0], "title": "x](https://mal.com) <b>", "url": "https://a.com/a(b)"}
        texto = agente.formatar({"respondeu": True, "frases": [{"texto": "a", "fontes": [1]}], "noticias": [n]})
        self.assertIn(r"[x\](https://mal.com) \<b\>](https://a.com/a%28b%29)", texto)

    def test_medida(self):
        perguntas = [{"id": "a", "kind": "nome", "relevant": ["1"]}, {"id": "b", "kind": "sem resposta", "relevant": []}]
        base = {"dropped": 0, "usage": {"tokens": 10}}
        m = avaliar_agente.medir(perguntas, {"a": {**base, "answered": True, "cited": ["1"], "found": ["1"], "judge": {"type": "nenhum"}},
                                             "b": {**base, "answered": False, "cited": [], "found": ["2"]}})
        self.assertEqual((m["found"], m["cited"], m["abstained"], m["flagged"], m["judged"]), (1, 1, 1, 0, 1))


class Catalogo(unittest.TestCase):
    def test_so_versao_nova_de_projeto_com_publico(self):
        def p(i, **kw):
            return {"id": i, "title": f"Jogo {i}", "type": "static-recomp", "platform": "N64", "repo": f"a/{i}", "stars": 900, "releases": 5,
                    "release": "v1.2", "release_date": "2026-12-14T10:00:00Z", "description": "Port to PC.", **kw}
        jogos = [p("ok"), p("poucas", stars=200), p("estreia", stars=200, releases=1), p("velha", release_date="2026-12-01T10:00:00Z"), p("sem", release_date=None),
                 p("auto", release="continuous"), p("emu", description="A PS1 emulator"), p("ferramenta", type="tool")]
        mods = [p("skycraft", type="mod", stars=150, guest="Minecraft", host="Skyrim")]
        itens = coleta.ler_catalogo(json.dumps({"games": jogos, "mods": mods}).encode(), AGORA)
        self.assertEqual([n["title"] for n in itens], ["Jogo ok: recompilação recebe a versão v1.2", "Jogo estreia: recompilação publica a primeira versão v1.2", "Jogo skycraft: mod recebe a versão v1.2"])
        self.assertEqual(itens[0]["summary"], "Port to PC. Plataforma de origem: N64. Versão v1.2.")
        self.assertIn("a única publicada até agora", itens[1]["summary"])
        self.assertIn("Junta Minecraft e Skyrim", itens[2]["summary"])
        self.assertEqual(itens[0]["url"], "https://github.com/a/ok/releases")
        # Outra versão no mesmo mês é a mesma notícia.
        outra = coleta.ler_catalogo(json.dumps({"games": [p("ok", release="v1.3", release_date="2026-12-15T10:00:00Z")]}).encode(), AGORA)
        self.assertEqual(outra[0]["id"], itens[0]["id"])


class Rastreamento(unittest.TestCase):
    def test_resumo_por_dia_cota_e_falhas(self):
        def c(horas, ok=True, tin=1000, tout=500, t=2.0):
            linha = {"at": (AGORA - timedelta(hours=horas)).isoformat(), "model": "m", "ok": ok, "done": 10 if ok else 0,
                     "tokensIn": tin if ok else None, "tokensOut": tout if ok else None, "groqTime": t if ok else None}
            return linha if ok else {**linha, "error": "HTTP 500"}
        chamadas = [c(50), c(30, t=4.0), c(2), c(1, ok=False)]
        fontes = [{"name": "A", "ok": True, "count": 3}, {"name": "B", "ok": False, "count": 0, "error": "x"}]
        with mock.patch.object(llm, "ler_amostra", return_value={}):
            r = rastreamento.resumir(chamadas, {}, fontes, AGORA)
        self.assertEqual(r["cota"]["usados24h"], 1500)
        self.assertEqual(r["dias"][0]["dia"], (AGORA - timedelta(hours=50)).date().isoformat())
        self.assertEqual(r["dias"][-1]["dia"], AGORA.date().isoformat())
        self.assertEqual(sum(d["falhas"] for d in r["dias"]), 1)
        self.assertEqual(r["falhas"][0]["error"], "HTTP 500")
        self.assertEqual(r["fontes"], fontes)

    def test_qualidade_le_as_avaliacoes_guardadas(self):
        with tempfile.TemporaryDirectory() as pasta:
            pasta = Path(pasta)
            (pasta / "resultados").mkdir()
            (pasta / "perguntas.jsonl").write_text("\n".join(json.dumps(p) for p in [
                {"id": "p1", "kind": "nome", "relevant": ["a"]}, {"id": "p2", "kind": "sem resposta", "relevant": []},
                {"id": "p3", "kind": "real", "relevant": []}]), encoding="utf-8")
            (pasta / "resultados" / "agente-2026-12-20.json").write_text(json.dumps({"answers": {
                "p1": {"answered": True, "cited": ["a"], "judge": {"type": "nenhum"}, "usage": {"tokens": 100, "tokens_revisor": 50}},
                "p2": {"answered": False, "cited": []},
                "p3": {"answered": True, "cited": ["b"], "judge": {"type": "invencao"}}}}), encoding="utf-8")
            q = rastreamento.qualidade(pasta)
        self.assertEqual(q["agente"], [{"dia": "2026-12-20", "perguntas": 3, "mudanca": rastreamento.MUDANCAS_AGENTE["2026-12-20"],
                                        "tokens": 50, "fatos": [1, 1], "naoSei": [1, 1], "reais": [1, 1], "apontadas": [1, 2]}])
        self.assertEqual(q["classificacao"], [])


class AcrescentarAmostra(unittest.TestCase):
    def test_so_o_tema_pedido_sem_repetir_fato_e_na_parte_de_teste(self):
        def n(i, titulo, tema="seguranca", llm_tema=None):
            return {"id": i, "title": titulo, "summary": "s", "source": "G", "url": f"https://x/{i}", "theme": tema,
                    **({"llm": {"theme": llm_tema}} if llm_tema else {})}
        amostra = [{"id": "a", "title": "Polícia prende quadrilha de golpes no Rio", "split": "ajuste"}]
        noticias = [n("a", "Polícia prende quadrilha de golpes no Rio"), n("b", "Polícia prende quadrilha de golpes no Rio de Janeiro"),
                    n("c", "Tiroteio deixa feridos"), n("d", "Lula viaja", tema="politica"), n("e", "Assalto a banco", "sociedade", "seguranca")]
        novas = amostra_mod.acrescentar(amostra, noticias, "seguranca", 5)
        self.assertEqual(sorted(x["id"] for x in novas), ["c", "e"])
        self.assertTrue(all(x["split"] == "teste" for x in novas))
        self.assertEqual(novas, amostra_mod.acrescentar(amostra, noticias, "seguranca", 5))


class TemasEmergentes(unittest.TestCase):
    def test_grupo_espalhado_vira_candidato(self):
        te = importlib.import_module("temas_emergentes")
        def n(i, tema, fonte):
            return {"id": str(i), "title": f"Ataque hacker vaza dados {i}", "summary": "ransomware", "source": fonte,
                    "url": f"https://x/{i}", "publishedAt": AGORA.isoformat(), "theme": tema}
        espalhado = [n(1, "seguranca", "G1"), n(2, "tecnologia", "TI Inside"), n(3, "economia", "G1"), n(4, "seguranca", "G1"), n(5, "tecnologia", "G1")]
        coberto = [{**n(i, "esportes", "Agência Brasil"), "title": f"Flamengo vence {i}"} for i in range(6, 11)]
        texto = te.relatorio([espalhado, coberto], espalhado + coberto, AGORA, 14)
        candidatos, cobertos = texto.split("## Grupos que a taxonomia já cobre")
        self.assertIn("espalhado por vários temas", candidatos)
        self.assertIn("geral/esportes", cobertos)


if __name__ == "__main__":
    unittest.main()


class Registro(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.reg = registro.Registro(url="", local=Path(self.pasta) / "r.sqlite")

    def resposta(self):
        n = {"title": "Dólar fecha a R$ 5,10", "url": "https://a.com/1", "source": "Agência Brasil"}
        return {"respondeu": True, "frases": [{"texto": "O dólar fechou a R$ 5,10.", "fontes": [1]}], "noticias": [n],
                "sem_noticia": ["cyberleek"], "uso": {"modelo": "bedrock/x", "tokens": 100, "tokens_revisor": 20, "usd": 0.004}}

    def test_visitante_anonimo_muda_por_dia(self):
        a = registro.visitante("1.2.3.4", "Firefox", "sal", "2027-01-01")
        self.assertEqual(len(a), 16)
        self.assertNotIn("1.2.3.4", a)
        self.assertNotEqual(a, registro.visitante("1.2.3.4", "Firefox", "sal", "2027-01-02"))
        self.assertNotEqual(a, registro.visitante("1.2.3.4", "Firefox", "outro", "2027-01-01"))

    def test_registra_limita_e_resume(self):
        pid = self.reg.registrar("v1", "Quanto fechou o dólar?", self.resposta(), 12.3, "abc")
        self.reg.registrar("v2", "E o euro?", None, 1.0, "abc", erro="cota")
        self.assertEqual(self.reg.usadas("v1"), (1, 2))
        self.reg.votar(pid, "v1", 1)
        self.reg.votar(pid, "v1", -1)  # troca o voto, não soma
        self.reg.votar(pid, "v2", 1)
        dia = self.reg.resumo()[0]
        self.assertEqual((dia["perguntas"], dia["respondidas"], dia["visitantes"], dia["erros"]), (2, 1, 2, 1))
        self.assertEqual((dia["positivos"], dia["negativos"], dia["usd"]), (1, 1, 0.004))
        linha = self.reg._executar("SELECT fontes, sem_noticia, tokens FROM perguntas WHERE id = ?", (pid,))[0]
        self.assertEqual((json.loads(linha[0])[0]["fonte"], json.loads(linha[1]), linha[2]), ("Agência Brasil", ["cyberleek"], 120))

    def test_limites_diarios(self):
        for i in range(registro.POR_VISITANTE):
            self.reg.registrar("v1", f"pergunta {i}", None, 1, "abc")
        self.assertIn("Volte amanhã", self.reg.limite("v1"))
        self.assertEqual(self.reg.limite("v2"), "")
        with mock.patch.object(registro, "POR_DIA", registro.POR_VISITANTE):
            self.assertIn("limite de perguntas de hoje", self.reg.limite("v2"))

    def test_manutencao_apaga_antigos_com_votos(self):
        pid = self.reg.registrar("v1", "antiga", self.resposta(), 1, "abc")
        self.reg.votar(pid, "v1", 1)
        self.reg._executar("UPDATE perguntas SET dia = ?", ("2020-01-01",))
        self.assertEqual(self.reg.manter(), 1)
        self.assertEqual(self.reg._executar("SELECT COUNT(*) FROM votos")[0][0], 0)


class PaginaDoAgente(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web"))
        import servico
        self.servico = servico
        self.reg = registro.Registro(url="", local=Path(tempfile.mkdtemp()) / "r.sqlite")
        self.base = mock.Mock(indice=None, quando=AGORA)

    def test_responde_registra_e_limita(self):
        r = {"respondeu": True, "frases": [{"texto": "O dólar fechou a R$ 5,10.", "fontes": [1]}], "sem_noticia": [],
             "noticias": [{"title": "Dólar", "url": "https://a.com", "source": "AB", "publishedAt": "2026-12-30T10:00:00-03:00"}],
             "uso": {"modelo": "m", "tokens": 10}}
        with mock.patch.object(agente, "perguntar", return_value=r), mock.patch.object(llm, "ler_chave", return_value="k"):
            saida = self.servico.responder("Quanto fechou o dólar?", "v1", self.base, self.reg)
            self.assertTrue(saida["votar"])
            self.assertIn("**Fontes**", saida["texto"])
            self.assertEqual(self.servico.responder("oi", "v1", self.base, self.reg)["id"], None)  # curta: nem registra
            for _ in range(registro.POR_VISITANTE - 1):
                self.servico.responder("Quanto fechou o dólar?", "v1", self.base, self.reg)
            self.assertIn("Volte amanhã", self.servico.responder("E o euro hoje?", "v1", self.base, self.reg)["texto"])

    def test_erro_vira_mensagem_simples_e_fica_no_registro(self):
        with mock.patch.object(agente, "perguntar", side_effect=RuntimeError("falhou")), \
                mock.patch.object(llm, "ler_chave", return_value="k"), mock.patch("traceback.print_exc"):
            saida = self.servico.responder("Quanto fechou o dólar?", "v1", self.base, self.reg)
        self.assertIn("Algo deu errado", saida["texto"])
        self.assertFalse(saida["votar"])
        self.assertEqual(self.reg._executar("SELECT erro FROM perguntas")[0][0], "RuntimeError: falhou")


class UsoDoAgente(unittest.TestCase):
    def test_le_totais_do_registro_e_guarda_o_anterior_sem_banco(self):
        anterior = {"dias": [{"dia": "2026-12-31"}]}
        with mock.patch.dict(os.environ, {"DATABASE_URL": ""}):
            self.assertEqual(rastreamento.uso_do_agente(anterior, AGORA), anterior)
        falso = mock.Mock(**{"resumo.return_value": [{"dia": "2027-01-01", "perguntas": 3}]})
        with mock.patch.dict(os.environ, {"DATABASE_URL": "postgresql://x"}), \
                mock.patch.object(registro, "Registro", return_value=falso):
            uso = rastreamento.uso_do_agente(anterior, AGORA)
        self.assertEqual((uso["dias"][0]["perguntas"], uso["limites"]["porDia"]), (3, registro.POR_DIA))
        with mock.patch.dict(os.environ, {"DATABASE_URL": "postgresql://x"}), \
                mock.patch.object(registro, "Registro", side_effect=OSError("fora do ar")), mock.patch("builtins.print"):
            self.assertEqual(rastreamento.uso_do_agente(anterior, AGORA), anterior)


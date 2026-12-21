"""
Mede quantas notícias a coleta deixa passar. Uso: python medir_perdas.py (precisa de internet)

A coleta é agendada de hora em hora, mas o GitHub a executa bem menos. Uma notícia se perde quando sai do feed,
ou fica além do limite de itens lido por fonte, antes da coleta seguinte. Para cada feed, o script lê o feed inteiro
agora e compara com o histórico:
- janela: quantas horas os itens lidos (até o limite) cobrem;
- ficaram de fora: itens que estão no feed agora, publicados antes da última coleta, e não estão no histórico.
  É uma contagem mínima: o que já saiu do feed não aparece mais. Só conta o que foi publicado depois que a fonte
  entrou no Radar. No arXiv, o limite é uma amostra de propósito (são centenas de artigos por dia), não perda.
"""

import json
import urllib.request
from datetime import datetime, timedelta

from radar import coleta, fontes, historico

REPOSITORIO = "caiorj2004/radar-editorial"


def ultimas_coletas(quantas: int = 30) -> list[datetime]:
    """Horários de início das últimas coletas agendadas, pela API pública do GitHub."""
    url = (f"https://api.github.com/repos/{REPOSITORIO}/actions/workflows/coletar.yml/runs"
           f"?event=schedule&status=success&per_page={quantas}")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "RadarEditorial"}), timeout=30) as r:
        corridas = json.load(r)["workflow_runs"]
    return sorted(datetime.fromisoformat(c["run_started_at"].replace("Z", "+00:00")) for c in corridas)


def main() -> None:
    agora = datetime.now(coleta.BRT)
    base = historico.carregar(coleta.PASTA_HISTORICO)
    vistos = {n["url"] for n in base.values()}
    estreia = {}
    for n in base.values():
        estreia[n["source"]] = min(estreia.get(n["source"], n["collectedAt"]), n["collectedAt"])
    coletas = ultimas_coletas()
    intervalos = sorted((b - a).total_seconds() / 3600 for a, b in zip(coletas, coletas[1:]))
    ultima = coletas[-1].astimezone(coleta.BRT)
    linhas = [f"Coletas agendadas que rodaram: {len(coletas)} entre {coletas[0]:%d/%m %H:%M} e {coletas[-1]:%d/%m %H:%M} UTC. "
              f"Intervalo mediano {intervalos[len(intervalos) // 2]:.1f} h, maior {intervalos[-1]:.1f} h.", "",
              "| Feed | Itens no feed | Limite | Horas cobertas pelo limite | Ficaram de fora | Feed fora de ordem |", "|---|---|---|---|---|---|"]
    total_fora = 0
    for cfg in fontes.FEEDS:
        bruto = b""
        try:
            bruto = coleta.baixar(cfg["url"])
            itens = coleta.ler_feed(bruto, {**cfg, "limite": 10_000}, agora)
        except Exception as erro:  # noqa: BLE001 — uma fonte fora do ar não para a medição
            linhas.append(f"| {cfg['nome']} | falhou ({type(erro).__name__}: {str(erro)[:60]}) | | | | |")
            linha_erro = getattr(erro, "position", (1, 0))
            trecho = bruto.decode("utf-8", "replace").splitlines()[linha_erro[0] - 1:linha_erro[0]] if bruto else []
            linhas.append(f"|  ↳ {repr(trecho[0][max(0, linha_erro[1] - 60):linha_erro[1] + 40]) if trecho else 'sem resposta'} | | | | | |")
            continue
        itens.sort(key=lambda n: n["publishedAt"], reverse=True)
        lidos = itens[:cfg["limite"]]
        horas = (agora - datetime.fromisoformat(lidos[-1]["publishedAt"])).total_seconds() / 3600 if lidos else 0
        desde = datetime.fromisoformat(estreia.get(cfg["fonte"], agora.isoformat()))
        fora = [n for n in itens if n["url"] not in vistos and desde < datetime.fromisoformat(n["publishedAt"]) < ultima
                and agora - datetime.fromisoformat(n["publishedAt"]) < timedelta(days=7)]
        # Fora da ordem: o feed não vem do mais novo para o mais velho, e a coleta lê só os primeiros.
        ordem = "sim" if [n["publishedAt"] for n in coleta.ler_feed(coleta.baixar(cfg["url"]), {**cfg, "limite": 10_000}, agora)] \
            != [n["publishedAt"] for n in itens] else ""
        if not cfg["nome"].startswith("arXiv"):
            total_fora += len(fora)
        linhas.append(f"| {cfg['nome']} | {len(itens)} | {cfg['limite']} | {horas:.0f} | {len(fora)} | {ordem} |")
        for n in fora[:3]:
            linhas.append(f"|  ↳ {n['publishedAt'][5:16]} {n['title'][:80]} | | | | | |")
    linhas += ["", f"Total que ficou de fora, sem o arXiv (mínimo, últimos 7 dias): {total_fora}."]
    print("\n".join(linhas))


if __name__ == "__main__":
    main()

# Radar Editorial

Painel pessoal de notícias com três seções: notícias gerais do Brasil e do mundo, Ciência de Dados & IA, e Games. As notícias vêm de feeds RSS e APIs públicas e sempre levam à fonte original.

**Situação:** coleta e painel prontos.

**Próximas etapas (ainda não implementadas):** classificar e resumir com LLM, e comparar três abordagens no mesmo conjunto rotulado à mão: palavras-chave, modelo supervisionado leve e LLM com taxonomia fixa. Os critérios são F1 por tema, custo e latência.

## Como rodar

Precisa só do Python 3.10 ou mais novo, sem instalar pacotes.

```bash
python servidor.py               # coleta e abre o painel em http://127.0.0.1:8000
python servidor.py --sem-coleta  # abre com os dados já coletados
python coletar.py                # só coleta
python -m unittest               # testes
```

## Como funciona

```
RSS e APIs → coletor → histórico (dados/historico/AAAA-MM.jsonl)
                          └→ últimos 31 dias (site/dados/noticias.json) → painel (site/index.html)
```

| Arquivo | Papel |
|---|---|
| `radar/fontes.py` | Lista de fontes. Para incluir um feed, acrescente um item. |
| `radar/coleta.py` | Baixa as fontes e converte tudo para um formato único. |
| `radar/classificacao.py` | Tema e UF por palavras-chave. É a linha de base para comparar com o LLM. |
| `radar/historico.py` | Ids, deduplicação e gravação. |
| `.github/workflows/coletar.yml` | Coleta a cada 3 horas no GitHub Actions. |

**Decisões**

- O **id** é calculado da URL sem rastreadores, então é o mesmo em toda coleta.
- **Duplicatas** são detectadas pela URL e por títulos quase iguais em até 3 dias. Números diferentes no título contam como notícias diferentes.
- A **data** é guardada em ISO 8601. Diário, semanal e mensal são calculados no navegador.
- Se uma **fonte falha**, as outras seguem e o histórico é mantido. O painel avisa quantas não responderam.
- Cada notícia registra **quem decidiu** o tema e a UF: a própria fonte (a editoria, por exemplo) ou o classificador, com a versão.
- São guardados só o título, um trecho de até 300 caracteres fornecido pelo feed e o link.

## Limitações conhecidas

- A classificação por palavras-chave erra quando o texto é ambíguo. Esse erro ainda não foi medido.
- Os feeds são nacionais; alguns estados quase não aparecem.
- A Agência FAPESP não informa a data no feed. Nesse caso vale a data da coleta, indicada no card.

## Fontes

Agência Brasil, G1 (Agro e Cultura), IBGE Notícias, Agência FAPESP, arXiv (cs.LG e stat.ML), Hugging Face Blog, Hacker News, Nintendo Life, Game Developer e GamesIndustry.biz.

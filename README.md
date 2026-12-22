# Radar Editorial

Painel pessoal de notícias com três seções: notícias gerais do Brasil e do mundo, Ciência de Dados & IA, e Games. As notícias vêm de feeds RSS e APIs públicas e sempre levam à fonte original.

**Painel:** https://caiorj2004.github.io/radar-editorial/ (no celular, dá para instalar como aplicativo)

**Situação:** coleta, painel, classificação e resumo por LLM prontos. A qualidade do LLM **ainda não foi medida**.

**Próximas etapas (ainda não implementadas):** rotular a amostra de 180 notícias e comparar três abordagens no mesmo conjunto rotulado à mão: palavras-chave, modelo supervisionado leve e LLM com taxonomia fixa. Os critérios são F1 por tema, custo e latência.

## Como rodar

Precisa só do Python 3.10 ou mais novo, sem instalar pacotes (menos para `avaliar.py`).

```bash
python servidor.py               # coleta e abre o painel em http://127.0.0.1:8000
python servidor.py --sem-coleta  # abre com os dados já coletados
python coletar.py                # só coleta
python rotular.py                # rotular a amostra à mão
python avaliar.py                # comparar as abordagens (pede o scikit-learn, abaixo)
python -m unittest               # testes
```

A classificação por LLM usa a [Groq](https://console.groq.com) e é opcional. Para usar no computador, crie um arquivo `.env` com `GROQ_API_KEY=sua_chave`. No GitHub, cadastre a chave como *repository secret* com o mesmo nome.

O GitHub Actions também grava em `dados/` e `site/dados/`. Para ver os dados de lá sem conflito, use `git pull` e `python servidor.py --sem-coleta`.

## Publicação

O workflow **Publicar painel** coloca a pasta `site/` no GitHub Pages depois de cada coleta e de cada mudança no painel. A página pública mostra título, resumo por IA e link. O trecho fornecido pela fonte fica só no histórico, que alimenta a IA.

O painel é um aplicativo web instalável (PWA) e abre sem internet com a última versão vista. O estilo é gerado pelo Tailwind: depois de mudar classes em `site/index.html`, rode o comando que está em `painel/tailwind.config.js`.

## Avaliação

Compara palavras-chave, TF-IDF + regressão logística e LLM nos mesmos rótulos manuais: F1 por tema, intervalo de confiança, confusões, custo e tempo. **Ainda não há resultados:** a rotulagem está em andamento.

```bash
pip install -r avaliacao/requirements.txt
python avaliar.py           # parte de ajuste, para melhorar prompt e regras
python avaliar.py --teste   # parte de teste, só para o resultado final
```

### Portão de qualidade

Toda PR roda `avaliar_prompt.py` (workflow **Avaliação do LLM**). Se mudou o prompt, o modelo ou a lista de temas, o LLM classifica de novo as 60 notícias da parte de ajuste, e a PR é reprovada se a qualidade cair além do limite em relação à `main`. Se nada disso mudou, usa as previsões guardadas em `avaliacao/previsoes.json`, sem gastar cota.

Ao aceitar um prompt novo, baixe o artefato `previsoes` da execução e atualize esse arquivo na mesma PR.

### Fidelidade dos resumos

Na mesma execução, um segundo modelo (Qwen) compara cada resumo com o título e o trecho da fonte e aponta invenções, distorções e mudanças no grau de certeza. Checagens por código procuram números que não estão na fonte, cópias longas e resumos compridos. Com `python conferir_resumos.py`, 30 decisões são conferidas à mão, sem ver o que o juiz disse, para medir o quanto dá para confiar nele.

Resultados em 17/12/2026, com o prompt `classificacao-v4` e 51 resumos:

- **Taxa estimada de resumos com erro: 2%**, podendo chegar a 12% (95%). Na conferência manual de 30, um tinha erro.
- **Erros plantados:** com um fato trocado de propósito em 20 resumos, o juiz pegou os 20 (`python testar_juiz.py`). Os erros foram escritos à mão e são mais nítidos que os de um modelo real.
- **Alarmes falsos:** dos 5 que ele apontou na primeira rodada, 4 estavam certos. Por isso ele avisa, mas não reprova a PR.
- **Instável nos casos sutis:** na segunda rodada, repetiu só 2 dos 5 apontamentos, e o único erro real ficou de fora.

O modelo supervisionado treina com notícias fora da amostra, usando o tema dado pela fonte, e com os rótulos manuais da parte de ajuste. Nenhuma notícia da parte de teste entra no treino. O relatório lista os temas com poucos exemplos de treino: o histórico ainda é curto.

## Agente "pergunte às notícias" (em construção)

`radar/agente.py` decide o que consultar: até 3 buscas no histórico, com filtros de assunto, local e período, e as cotações de dólar (PTAX, Banco Central) e bitcoin (CoinGecko). Cada frase da resposta aponta suas fontes, e frases sem fonte ou com números que não estão nas fontes são descartadas em código. Uma oração de comentário no fim da frase (", refletindo…") é cortada quando a fonte não usa esse verbo. Depois, um segundo modelo (`gpt-oss-120b`) compara cada frase com as notícias citadas e corrige ou corta o que não confere; o Nova Pro, pelo AWS Bedrock, é a reserva quando a Groq recusa (como segunda opinião, não pegou erros a mais no teste do revisor). `python avaliar_agente.py` mede as respostas. Toda noite, a avaliação continua na main de onde parou até responder todas as perguntas, e o resultado aparece na página de rastreamento. `python avaliar_revisor.py` mede só o revisor, em frases rotuladas à mão; o conjunto de validação não é usado para ajustar nada.

`agente/dicionario.jsonl` é um dicionário de termos: liga o jeito de perguntar ("treta de IA") às palavras que as notícias usam (processo, *lawsuit*, OpenAI, Grok). O significado ajuda o modelo a entender a pergunta, mas não vale como fonte. Em "últimas notícias do Brasil", que não traz assunto, entram as de maior repercussão: as que têm mais notícias parecidas na semana.

### Busca

`radar/busca.py` procura no histórico por palavras (BM25), por significado (embeddings multilíngues) ou combinando os dois. `python avaliar_busca.py` mede com 32 perguntas escritas com palavras diferentes das dos títulos, muitas em português sobre notícias em inglês. Resultado em 17/12/2026, com 500 notícias:

| Método | Em 1º | Entre as 5 primeiras | MRR |
|---|---|---|---|
| palavras | 44% | 75% | 0,56 |
| significado | 50% | 91% | 0,68 |
| hibrida | 56% | 91% | 0,71 |

As perguntas foram escritas por quem desenvolveu a busca, com ajuda de IA, e o mesmo conjunto serviu para escolher o método. É um número para comparar métodos, não uma previsão de uso real.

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
| `radar/taxonomia.py` | Lista oficial de temas e locais. |
| `radar/llm.py` | Classificação e resumo por LLM, em lotes. |
| `prompts/` | Prompts versionados. Mudança de texto vira arquivo novo. |
| `dados/llm/chamadas.jsonl` | Tokens e latência de cada chamada ao LLM. |
| `radar/amostra.py` | Sorteio da amostra para rotular. |
| `rotular.py` e `avaliacao/` | Página e guia de rotulagem, amostra e rótulos. |
| `radar/supervisionado.py`, `radar/metricas.py`, `avaliar.py` | Modelo supervisionado, métricas e comparação. |
| `radar/historico.py` | Ids, deduplicação e gravação. |
| `.github/workflows/coletar.yml` | Coleta no GitHub Actions, agendada de hora em hora (o GitHub pode pular horários). |

**Decisões**

- O **id** é calculado da URL sem rastreadores, então é o mesmo em toda coleta.
- **Duplicatas** são detectadas pela URL e por títulos quase iguais em até 3 dias. Números diferentes no título contam como notícias diferentes.
- A **data** é guardada em ISO 8601. Diário, semanal e mensal são calculados no navegador.
- Se uma **fonte falha**, as outras seguem e o histórico é mantido. O painel avisa quantas não responderam.
- Cada notícia registra **quem decidiu** o tema e a UF: a própria fonte (a editoria, por exemplo) ou o classificador, com a versão.
- O LLM processa cada notícia **uma vez**, e de novo só se a lista de temas mudar. Quando a mudança atinge só um assunto (o tema Cibersegurança, em 21/12), só as notícias que falam dele são refeitas (`taxonomia.AFETADAS`). O resultado é guardado ao lado da classificação original, com modelo e prompt, para as abordagens poderem ser comparadas.
- O **resumo** usa só o título e o trecho do feed, e aparece marcado como IA. Sem trecho, não há resumo.
- São guardados só o título, um trecho de até 300 caracteres fornecido pelo feed, o resumo e o link.

## Limitações conhecidas

- A classificação por palavras-chave erra quando o texto é ambíguo. Esse erro ainda não foi medido, nem o do LLM.
- Os feeds são nacionais; alguns estados quase não aparecem.
- A Agência FAPESP não informa a data no feed. Nesse caso vale a data da coleta, indicada no card.

### AWS Bedrock (opcional)

Modelos Amazon Nova servem para medir e comparar o revisor do agente (`python avaliar_revisor.py`). O agente público continua na Groq, porque os créditos da AWS acabam.

O usuário IAM do projeto só pode chamar modelos Nova:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "SoModelosNova",
    "Effect": "Allow",
    "Action": "bedrock:InvokeModel",
    "Resource": [
      "arn:aws:bedrock:*:*:inference-profile/us.amazon.nova-*",
      "arn:aws:bedrock:*::foundation-model/amazon.nova-*"
    ]
  }]
}
```

As chaves vão nos secrets do GitHub (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`) e, no computador, no `.env`. Cada chamada fica em `dados/llm/bedrock.jsonl`, com tokens e custo estimado.

## Temas emergentes

`python temas_emergentes.py` agrupa as notícias das últimas duas semanas pelo significado (os vetores da busca do agente e HDBSCAN) e aponta os grupos que a lista de temas espalha por vários temas ou joga em Sociedade. O relatório fica em `avaliacao/temas_emergentes.md`. É uma lista de candidatos para revisão humana; nenhum tema novo entra sem aprovação. Foi assim que entrou o tema Cibersegurança. A ideia vem da clusterização de notícias regulatórias com TF-IDF e K-Means que fiz na ANTT, agora com vetores de significado e sem escolher o número de grupos.

## Rastreamento do LLM

A página `rastreamento.html` do painel (link no rodapé) mostra, a partir de `dados/llm/chamadas.jsonl`: tokens por dia frente à cota da Groq, chamadas com falha, tempo de processamento por lote (mediana e p95), notícias à espera do LLM, quantas notícias foram classificadas por cada versão do prompt e a situação de cada fonte na última coleta. Ao lado, a qualidade: os resultados guardados em `avaliacao/` da classificação, dos resumos, da busca e do agente. O arquivo `site/dados/rastreamento.json` é refeito a cada coleta e a cada publicação.

## Fontes

Agência Brasil, G1 (Agro, Cultura, Economia, Mundo e Tecnologia), TI Inside, TechCrunch, The Verge, Gizmodo e MIT Technology Review (IA), IBGE Notícias, Agência FAPESP, arXiv (cs.LG e stat.ML), Hugging Face Blog, Hacker News (dados, IA e decompilação de jogos), Nintendo Life, Time Extension, Indie Games Plus, Game Developer, GamesIndustry.biz e o catálogo aberto [Awesome Decomp Games](https://github.com/SubmitGame/awesome-decomp-games) (CC0), de onde vêm as versões novas de recompilações, decompilações e mods com mais público.

Também entram os blogs da OpenAI e do Google DeepMind, marcados como "(empresa)": trazem a versão da própria empresa, e o agente atribui a elas o que dizem. Os casos de clientes do blog da OpenAI ficam de fora, e textos marcados como patrocinados não entram, de nenhuma fonte. Só título, resumo próprio e link são guardados e exibidos.

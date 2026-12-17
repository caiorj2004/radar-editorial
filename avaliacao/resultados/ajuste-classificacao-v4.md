# Resultado: parte de ajuste

60 notícias rotuladas à mão. LLM: `openai/gpt-oss-120b`, prompt `classificacao-v4`. Gerado em 2026-12-17.

| Abordagem | F1 macro (IC 95%) | Acurácia | Com “também aceito” | Local | US$ por mil | ms por notícia |
|---|---|---|---|---|---|---|
| Só palavras-chave | **0,32** (0,19 a 0,42) | 37% | 40% | — | 0,00 | 0,1 |
| Editoria da fonte + palavras-chave | **0,47** (0,39 a 0,62) | 55% | 60% | 85% | 0,00 | 0,1 |
| TF-IDF + regressão logística | **0,37** (0,27 a 0,48) | 48% | 50% | — | 0,00 | 0,1 |
| LLM | **0,74** (0,61 a 0,88) | 80% | 87% | 85% | 0,17 | 256,6 |

O tempo do LLM é só o processamento na Groq, sem a rede. A amostra é equilibrada por tema, então a acurácia não é a esperada no dia a dia.

## LLM contra as outras

- **Só palavras-chave:** diferença de F1 entre 0,32 e 0,57 (o LLM é melhor)
- **Editoria da fonte + palavras-chave:** diferença de F1 entre 0,14 e 0,37 (o LLM é melhor)
- **TF-IDF + regressão logística:** diferença de F1 entre 0,22 e 0,52 (o LLM é melhor)

O modelo supervisionado treinou com 284 notícias. Temas com menos de 10 exemplos, em que ele sai prejudicado: Computação & HPC (3), Mercado & Tendências (2), Clima & Meio Ambiente (6), eSports (1), Educação (5), Esportes (4), Saúde (7), Segurança Pública (1), Sociedade (5).

## F1 por tema

| Tema | Notícias | Só palavras-chave | Editoria da fonte + palavras-chave | TF-IDF + regressão logística | LLM |
|---|---|---|---|---|---|
| Ciência de Dados & Estatística ⚠ | 2 | 0,00 | 0,67 | 0,67 | 0,67 |
| Computação & HPC ⚠ | 3 | 0,00 | 0,00 | 0,00 | 0,80 |
| IA & LLMs | 5 | 0,00 | 0,36 | 0,73 | 0,67 |
| Indústria ⚠ | 4 | 0,00 | 0,33 | 0,73 | 0,80 |
| Lançamentos & Atualizações | 5 | 0,00 | 0,91 | 1,00 | 0,89 |
| Mercado & Tendências ⚠ | 1 | 0,00 | 0,00 | 0,00 | 0,00 |
| Agro | 5 | 0,57 | 0,91 | 0,37 | 0,75 |
| Clima & Meio Ambiente ⚠ | 2 | 0,50 | 0,80 | 1,00 | 0,80 |
| Cultura ⚠ | 1 | 1,00 | 0,67 | 0,67 | 1,00 |
| eSports ⚠ | 1 | 0,00 | 0,00 | 0,00 | 0,00 |
| Economia | 6 | 0,25 | 0,33 | 0,00 | 0,77 |
| Educação | 5 | 0,50 | 0,80 | 0,57 | 1,00 |
| Esportes ⚠ | 3 | 0,50 | 1,00 | 0,00 | 1,00 |
| Política | 6 | 0,57 | 0,50 | 0,59 | 0,60 |
| Saúde | 5 | 0,71 | 0,73 | 0,00 | 0,83 |
| Segurança Pública ⚠ | 1 | 0,67 | 0,00 | 0,00 | 1,00 |
| Sociedade | 5 | 0,23 | 0,00 | 0,00 | 1,00 |

⚠ Menos de 5 notícias: o valor não é confiável.

## Confusões mais comuns

- **Só palavras-chave:** Lançamentos & Atualizações → Sociedade (5); IA & LLMs → Sociedade (5); Economia → Política (4); Educação → Saúde (3); Indústria → Sociedade (3)
- **Editoria da fonte + palavras-chave:** Sociedade → Economia (4); Economia → Política (3); IA & LLMs → Mercado & Tendências (3); Política → Saúde (2); Indústria → Comunidade Indie & IA/Devs (2)
- **TF-IDF + regressão logística:** Sociedade → Agro (5); Economia → Política (5); Saúde → Agro (4); Esportes → Agro (2); Educação → Agro (2)
- **LLM:** Política → Saúde (2); Agro → Economia (2); Política → Clima & Meio Ambiente (1); Economia → Política (1); eSports → Indústria (1)

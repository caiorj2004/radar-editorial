# Resultado: parte de ajuste

60 notícias rotuladas à mão. LLM: `openai/gpt-oss-120b`, prompt `classificacao-v3`. Gerado em 2026-12-16.

| Abordagem | F1 macro (IC 95%) | Acurácia | Com “também aceito” | Local | US$ por mil | ms por notícia |
|---|---|---|---|---|---|---|
| Só palavras-chave | **0,32** (0,19 a 0,42) | 37% | 40% | — | 0,00 | 0,1 |
| Editoria da fonte + palavras-chave | **0,47** (0,39 a 0,62) | 55% | 60% | 85% | 0,00 | 0,1 |
| TF-IDF + regressão logística | **0,29** (0,20 a 0,39) | 40% | 42% | — | 0,00 | 0,1 |
| LLM | **0,73** (0,61 a 0,83) | 73% | 80% | 90% | 0,16 | 219,5 |

O tempo do LLM é só o processamento na Groq, sem a rede. A amostra é equilibrada por tema, então a acurácia não é a esperada no dia a dia.

## LLM contra as outras

- **Só palavras-chave:** diferença de F1 entre 0,27 e 0,54 (o LLM é melhor)
- **Editoria da fonte + palavras-chave:** diferença de F1 entre 0,09 e 0,34 (o LLM é melhor)
- **TF-IDF + regressão logística:** diferença de F1 entre 0,29 e 0,55 (o LLM é melhor)

O modelo supervisionado treinou com 242 notícias. Temas com menos de 10 exemplos, em que ele sai prejudicado: Ciência de Dados & Estatística (2), Computação & HPC (3), Mercado & Tendências (1), Clima & Meio Ambiente (4), eSports (1), Educação (5), Esportes (4), Saúde (7), Segurança Pública (1), Sociedade (5).

## F1 por tema

| Tema | Notícias | Só palavras-chave | Editoria da fonte + palavras-chave | TF-IDF + regressão logística | LLM |
|---|---|---|---|---|---|
| Ciência de Dados & Estatística ⚠ | 2 | 0,00 | 0,67 | 0,00 | 0,67 |
| Computação & HPC ⚠ | 3 | 0,00 | 0,00 | 0,00 | 0,67 |
| IA & LLMs | 5 | 0,00 | 0,36 | 0,67 | 0,67 |
| Indústria ⚠ | 4 | 0,00 | 0,33 | 0,53 | 1,00 |
| Lançamentos & Atualizações | 5 | 0,00 | 0,91 | 0,57 | 1,00 |
| Mercado & Tendências ⚠ | 1 | 0,00 | 0,00 | 0,00 | 0,00 |
| Agro | 5 | 0,57 | 0,91 | 0,33 | 0,80 |
| Clima & Meio Ambiente ⚠ | 2 | 0,50 | 0,80 | 1,00 | 0,80 |
| Cultura ⚠ | 1 | 1,00 | 0,67 | 0,67 | 1,00 |
| eSports ⚠ | 1 | 0,00 | 0,00 | 0,00 | 1,00 |
| Economia | 6 | 0,25 | 0,33 | 0,00 | 0,44 |
| Educação | 5 | 0,50 | 0,80 | 0,57 | 0,83 |
| Esportes ⚠ | 3 | 0,50 | 1,00 | 0,00 | 1,00 |
| Política | 6 | 0,57 | 0,50 | 0,62 | 0,62 |
| Saúde | 5 | 0,71 | 0,73 | 0,00 | 0,91 |
| Segurança Pública ⚠ | 1 | 0,67 | 0,00 | 0,00 | 1,00 |
| Sociedade | 5 | 0,23 | 0,00 | 0,00 | 0,00 |

⚠ Menos de 5 notícias: o valor não é confiável.

## Confusões mais comuns

- **Só palavras-chave:** Lançamentos & Atualizações → Sociedade (5); IA & LLMs → Sociedade (5); Economia → Política (4); Educação → Saúde (3); Indústria → Sociedade (3)
- **Editoria da fonte + palavras-chave:** Sociedade → Economia (4); Economia → Política (3); IA & LLMs → Mercado & Tendências (3); Política → Saúde (2); Indústria → Comunidade Indie & IA/Devs (2)
- **TF-IDF + regressão logística:** Sociedade → Agro (5); Saúde → Agro (5); Economia → Política (5); Educação → Agro (3); Esportes → Agro (2)
- **LLM:** Economia → Política (3); Sociedade → Tecnologia (2); Sociedade → Educação (2); Sociedade → Economia (1); Política → Saúde (1)

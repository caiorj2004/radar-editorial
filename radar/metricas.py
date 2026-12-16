"""Métricas da avaliação, só com a biblioteca padrão."""

import random


def f1_por_tema(reais: list[str], previstos: list[str]) -> dict:
    """Só para temas que aparecem nos rótulos. Errar para um tema fora deles já conta como erro no tema real."""
    saida = {}
    for tema in sorted(set(reais)):
        acertos = sum(r == p == tema for r, p in zip(reais, previstos))
        ditos, total = previstos.count(tema), reais.count(tema)
        precisao = acertos / ditos if ditos else 0.0
        cobertura = acertos / total
        f1 = 2 * precisao * cobertura / (precisao + cobertura) if acertos else 0.0
        saida[tema] = {"precision": precisao, "recall": cobertura, "f1": f1, "support": total}
    return saida


def f1_macro(reais: list[str], previstos: list[str]) -> float:
    por_tema = f1_por_tema(reais, previstos)
    return sum(m["f1"] for m in por_tema.values()) / len(por_tema)


def acuracia(reais: list[str], previstos: list[str]) -> float:
    return sum(r == p for r, p in zip(reais, previstos)) / len(reais)


def confusoes(reais: list[str], previstos: list[str]) -> dict:
    """Matriz de confusão esparsa: {real: {previsto: quantas}}."""
    matriz = {}
    for r, p in zip(reais, previstos):
        linha = matriz.setdefault(r, {})
        linha[p] = linha.get(p, 0) + 1
    return matriz


def intervalo(calcular, n: int, repeticoes: int = 1000, semente: int = 42) -> tuple[float, float]:
    """Intervalo de 95% por bootstrap. calcular recebe os índices sorteados."""
    sorteio = random.Random(semente)
    valores = sorted(calcular([sorteio.randrange(n) for _ in range(n)]) for _ in range(repeticoes))
    return valores[int(0.025 * repeticoes)], valores[int(0.975 * repeticoes) - 1]

"""
Fidelidade dos resumos: um segundo modelo compara cada resumo com o título e o trecho da fonte.

O juiz é de outra família (Qwen) que não a do modelo que escreve (gpt-oss), para não avaliar a própria escrita.
Ele também erra: por isso uma parte das decisões é conferida à mão (conferir_resumos.py).
"""

import hashlib
import json
import math
import random
import re
import time

from . import llm

MODELO = "qwen/qwen3.8-27b"
PROMPT = "juiz-resumo-v1"
TIPOS = ["nenhum", "invencao", "distorcao", "certeza"]
POR_LOTE = 5  # lotes pequenos: o juiz precisa comparar com atenção
PARA_CONFERIR = 30
PAUSA = 35  # segundos entre lotes, para caber em 8 mil tokens por minuto


def montar_pedido(lote: list[dict]) -> dict:
    itens = [{"n": i, "titulo": x["title"], "trecho": x["excerpt"], "resumo": x["summary"]} for i, x in enumerate(lote)]
    campos = {"n": {"type": "integer"}, "problema": {"type": "string"}, "tipo": {"type": "string", "enum": TIPOS}}
    item = {"type": "object", "properties": campos, "required": list(campos), "additionalProperties": False}
    esquema = {"type": "object", "properties": {"itens": {"type": "array", "items": item}},
               "required": ["itens"], "additionalProperties": False}
    return {
        "model": MODELO,
        "temperature": 0,
        "max_completion_tokens": 5000,
        "messages": [{"role": "system", "content": (llm.RAIZ / "prompts" / f"{PROMPT}.md").read_text(encoding="utf-8")},
                     {"role": "user", "content": json.dumps(itens, ensure_ascii=False)}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "itens", "strict": True, "schema": esquema}},
    }


def impressao_digital(resumos: list[dict]) -> str:
    return hashlib.sha256(json.dumps(montar_pedido(resumos), ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def julgar(resumos: list[dict], chave: str) -> dict:
    """{"items": {id: {"type", "problem"}}, "tokens": total}. Quem ficar sem resposta duas vezes não entra em items."""
    decisoes, tokens = {}, 0
    for _ in range(2):
        faltam = [x for x in resumos if x["id"] not in decisoes]
        for i in range(0, len(faltam), POR_LOTE):
            lote = faltam[i:i + POR_LOTE]
            if tokens:
                time.sleep(PAUSA)
            try:
                resposta = llm.chamar(montar_pedido(lote), chave)
                tokens += (resposta.get("usage") or {}).get("total_tokens") or 0
                for r in json.loads(resposta["choices"][0]["message"]["content"])["itens"]:
                    if 0 <= r["n"] < len(lote) and r["tipo"] in TIPOS:
                        decisoes.setdefault(lote[r["n"]]["id"], {"type": r["tipo"], "problem": r["problema"].strip()})
            except (ValueError, KeyError, TypeError, IndexError) as erro:
                print(f"Juiz: lote com erro ({erro})")
    return {"items": decisoes, "tokens": tokens}


def _numeros(texto: str) -> set:
    return {re.sub(r"\D", "", m) for m in re.findall(r"\d+(?:[.,]\d+)*", texto)}


def _palavras(texto: str) -> list[str]:
    return re.findall(r"\w+", texto.lower())


def maior_copia(resumo: str, trecho: str) -> int:
    """Maior sequência de palavras do resumo que aparece igual no trecho."""
    r, t = _palavras(resumo), " " + " ".join(_palavras(trecho)) + " "
    maior = 0
    for i in range(len(r)):
        while i + maior < len(r) and " " + " ".join(r[i:i + maior + 1]) + " " in t:
            maior += 1
    return maior


def verificar(x: dict) -> list[str]:
    """Checagens por código, sem modelo."""
    avisos = []
    if len(x["summary"].split()) > 45:
        avisos.append("mais de 45 palavras")
    novos = _numeros(x["summary"]) - _numeros(f"{x['title']} {x['excerpt']}")
    if novos:
        avisos.append("número que não está na fonte: " + ", ".join(sorted(novos)))
    if maior_copia(x["summary"], x["excerpt"]) >= 12:
        avisos.append("12 ou mais palavras seguidas copiadas")
    return avisos


def sortear_para_conferir(decisoes: dict) -> list[str]:
    """Até metade de apontados e o resto de aprovados, misturados. Quem confere não sabe qual é qual."""
    sorteio = random.Random(42)
    apontados = sorted(i for i, d in decisoes.items() if d["type"] != "nenhum")
    aprovados = sorted(i for i, d in decisoes.items() if d["type"] == "nenhum")
    sorteio.shuffle(apontados), sorteio.shuffle(aprovados)
    escolhidos = apontados[:PARA_CONFERIR // 2]
    escolhidos += aprovados[:PARA_CONFERIR - len(escolhidos)]
    sorteio.shuffle(escolhidos)
    return escolhidos


def teto(erros: int, vistos: int, total: int) -> float:
    """Maior taxa de erro, no total, compatível com ter visto só esses erros (95%, binomial exata)."""
    if vistos >= total:
        return erros / total if total else 0.0
    if not vistos:
        return 1.0
    baixo, alto = erros / vistos, 1.0
    for _ in range(50):
        p = (baixo + alto) / 2
        chance = sum(math.comb(vistos, k) * p**k * (1 - p) ** (vistos - k) for k in range(erros + 1))
        baixo, alto = (p, alto) if chance > 0.05 else (baixo, p)
    return baixo


def comparar(decisoes: dict, humano: dict) -> dict:
    """Acerto do juiz contra a conferência manual. humano: {id: True se o resumo é fiel}."""
    conta = {"certo_infiel": 0, "alarme_falso": 0, "deixou_passar": 0, "certo_fiel": 0}
    for i, fiel in humano.items():
        apontou = decisoes[i]["type"] != "nenhum"
        conta["alarme_falso" if apontou and fiel else "certo_infiel" if apontou
              else "certo_fiel" if fiel else "deixou_passar"] += 1
    apontados = sum(d["type"] != "nenhum" for d in decisoes.values())
    conferidos_ap = conta["certo_infiel"] + conta["alarme_falso"]
    conferidos_ok = conta["certo_fiel"] + conta["deixou_passar"]
    # A conferência pega apontados em excesso, então cada grupo é levado de volta ao seu tamanho real.
    if (apontados and not conferidos_ap) or (apontados < len(decisoes) and not conferidos_ok):
        infieis = None
    else:
        infieis = ((apontados * conta["certo_infiel"] / conferidos_ap if conferidos_ap else 0)
                   + ((len(decisoes) - apontados) * conta["deixou_passar"] / conferidos_ok if conferidos_ok else 0)) / len(decisoes)
    maximo = (apontados * teto(conta["certo_infiel"], conferidos_ap, apontados)
              + (len(decisoes) - apontados) * teto(conta["deixou_passar"], conferidos_ok, len(decisoes) - apontados)) / len(decisoes)
    return {**conta, "taxa_infieis": infieis, "taxa_maxima": maximo}

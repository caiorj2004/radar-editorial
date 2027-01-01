"""
Mostra o que o registro de uso do agente guardou: uso por dia e as últimas perguntas, com erro, tempo e custo.
Lê o Postgres pelo DATABASE_URL (secret do GitHub). Não mostra o código do visitante.

Uso: python conferir_registro.py [quantas]
"""
import sys

from radar import registro


def main() -> None:
    quantas = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    reg = registro.Registro()
    print("Banco:", "Postgres" if reg.postgres else "SQLite local (sem DATABASE_URL)")
    print("\n| Dia | Perguntas | Respondidas | Visitantes | US$ | Tempo médio (s) | Erros | 👍 | 👎 |\n|---|---|---|---|---|---|---|---|---|")
    for d in reg.resumo(365):
        print(f"| {d['dia']} | {d['perguntas']} | {d['respondidas']} | {d['visitantes']} | {d['usd']} | {d['segundos']} | "
              f"{d['erros']} | {d['positivos']} | {d['negativos']} |")
    linhas = reg._executar("SELECT id, quando, pergunta, respondeu, modelo, segundo_redator, tokens, usd, segundos, erro, "
                           "SUBSTR(resposta, 1, 160) FROM perguntas ORDER BY id DESC LIMIT ?", (quantas,))
    print(f"\nÚltimas {len(linhas)} perguntas:")
    for i, quando, pergunta, resp, modelo, seg2, tokens, usd, segundos, erro, resposta in linhas:
        print(f"\n#{i} {quando} | respondeu={bool(resp)} | {modelo}{' + 20b' if seg2 else ''} | {tokens} tokens | "
              f"US$ {usd} | {segundos} s")
        print(f"  P: {pergunta}")
        if erro:
            print(f"  ERRO: {erro}")
        if resposta:
            print(f"  R: {resposta}")


if __name__ == "__main__":
    main()

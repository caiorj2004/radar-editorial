"""
Modelos do AWS Bedrock (Amazon Nova) pela API Converse, com a mesma cara das chamadas à Groq.

Serve para o desenvolvimento e a avaliação: créditos da AWS acabam, então o agente público continua na Groq.
Credenciais: AWS_ACCESS_KEY_ID e AWS_SECRET_ACCESS_KEY no ambiente (secrets do GitHub) ou no .env do computador.
O usuário IAM do projeto só pode chamar modelos Nova (ver README). Cada chamada é registrada com tokens e custo.

Nos nomes de modelo do agente, o prefixo "bedrock/" manda a chamada para cá: "bedrock/us.amazon.nova-pro-v1:0".
"""

import os
import time

from . import llm

PREFIXO = "bedrock/"
REGIAO = "us-east-1"
# US$ por milhão de tokens (entrada, saída), só para estimar o custo; confira na página de preços da AWS.
PRECOS = {"us.amazon.nova-pro-v1:0": (0.80, 3.20), "us.amazon.nova-2-lite-v1:0": (0.30, 2.50),
          "us.amazon.nova-lite-v1:0": (0.06, 0.24)}
REGISTRO = llm.RAIZ / "dados" / "llm" / "bedrock.jsonl"
ULTIMO = {"usd": 0.0}  # custo da última chamada, para quem chamou somar ao uso da pergunta
VARIAVEIS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION")

_cliente = None


class SemAcesso(Exception):
    """Sem credenciais, sem boto3 ou modelo não liberado: o agente passa para o próximo modelo."""


def carregar_env() -> None:
    """No computador, as chaves ficam no .env (fora do Git). Variáveis já definidas têm prioridade."""
    env = llm.RAIZ / ".env"
    if not env.exists():
        return
    for linha in env.read_text(encoding="utf-8-sig").splitlines():
        nome, _, valor = linha.partition("=")
        if nome.strip() in VARIAVEIS and not os.environ.get(nome.strip()):
            os.environ[nome.strip()] = valor.strip().strip("\"'")


def disponivel() -> bool:
    carregar_env()
    try:
        import boto3  # noqa: F401
    except ImportError:
        return False
    return bool(os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"))


def cliente():
    global _cliente
    if _cliente is None:
        if not disponivel():
            raise SemAcesso("sem credenciais da AWS ou sem boto3")
        import boto3
        from botocore.config import Config
        _cliente = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION") or REGIAO,
                                config=Config(retries={"max_attempts": 4, "mode": "adaptive"}, read_timeout=120))
    return _cliente


def completar(dados, esquema: dict):
    """A Groq garante os campos obrigatórios do esquema; o Bedrock não (em 29/12 o Nova omitiu "outra_busca").
    Campo obrigatório que faltar recebe o valor vazio do seu tipo."""
    vazio = {"string": "", "boolean": False, "array": [], "integer": 0, "number": 0, "object": {}}
    if esquema.get("type") == "object" and isinstance(dados, dict):
        for campo, sub in esquema.get("properties", {}).items():
            if campo not in dados and campo in esquema.get("required", []):
                dados[campo] = vazio.get(sub.get("type"), None)
            if campo in dados:
                dados[campo] = completar(dados[campo], sub)
    elif esquema.get("type") == "array" and isinstance(dados, list):
        return [completar(x, esquema.get("items", {})) for x in dados]
    return dados


def pedir(modelo: str, sistema: str, usuario: str, nome: str, esquema: dict, max_tokens: int = 3000) -> tuple[dict, int]:
    """(resposta no esquema, tokens usados). A saída estruturada vem de uma ferramenta que o modelo é obrigado a usar."""
    try:
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:  # sem boto3, cliente() já recusa; aqui só para os testes, que trocam o cliente
        BotoCoreError = ClientError = type("SemBoto", (Exception,), {})

    modelo = modelo.removeprefix(PREFIXO)
    ferramenta = {"toolSpec": {"name": nome, "description": "Registra a resposta.", "inputSchema": {"json": esquema}}}
    comeco = time.monotonic()
    try:
        r = cliente().converse(
            modelId=modelo, system=[{"text": sistema}], messages=[{"role": "user", "content": [{"text": usuario}]}],
            toolConfig={"tools": [ferramenta], "toolChoice": {"tool": {"name": nome}}},
            inferenceConfig={"maxTokens": max_tokens, "temperature": 0})
    except ClientError as erro:
        codigo = erro.response["Error"]["Code"]
        if codigo in ("AccessDeniedException", "ResourceNotFoundException", "UnrecognizedClientException"):
            raise SemAcesso(f"{codigo}: {erro.response['Error'].get('Message', '')[:200]}") from None
        if codigo in ("ThrottlingException", "ServiceQuotaExceededException"):
            raise llm.LimiteAtingido(f"Bedrock: {codigo}") from None
        raise ValueError(f"Bedrock {codigo}: {erro.response['Error'].get('Message', '')[:300]}") from None
    except BotoCoreError as erro:
        raise ValueError(f"Bedrock: {erro}") from None
    uso = r.get("usage") or {}
    entrada, saida = uso.get("inputTokens", 0), uso.get("outputTokens", 0)
    preco = PRECOS.get(modelo, (0, 0))
    ULTIMO["usd"] = round((entrada * preco[0] + saida * preco[1]) / 1e6, 6)
    llm._registrar(REGISTRO, {"at": llm.datetime.now().astimezone().isoformat(timespec="seconds"), "model": modelo,
                              "tool": nome, "tokensIn": entrada, "tokensOut": saida,
                              "usd": round((entrada * preco[0] + saida * preco[1]) / 1e6, 6),
                              "seconds": round(time.monotonic() - comeco, 2)})
    if r.get("stopReason") == "max_tokens":
        raise ValueError("Bedrock: resposta cortada pelo limite de tokens")
    for bloco in r["output"]["message"]["content"]:
        if "toolUse" in bloco:
            return completar(bloco["toolUse"]["input"], esquema), entrada + saida
    raise ValueError("Bedrock: o modelo respondeu sem usar a ferramenta")

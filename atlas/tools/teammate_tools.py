"""Team mode: let the active model consult a second model as a teammate.

The primary provider drives the agent loop (it has all the tools). When team
mode is on and a teammate provider is configured, the primary gets a
`consult_teammate` tool: it hands a focused question plus shared context to the
second model and gets its reasoning back. This is the "two lanes of the same
work" pattern — the local model does the hands-on execution and can delegate a
sub-problem (analysis, a second opinion, a plan review, a hard reasoning step)
to a stronger cloud model, then act on the answer.

The teammate is consulted without tools, so it is a pure reasoning call: fast,
predictable, and it cannot run anything on its own.
"""
from __future__ import annotations

from atlas.core.llm_client import LLMClient
from atlas.tools.registry import registry

TEAMMATE_SYSTEM = """Você é o parceiro de equipe (teammate) do agente Alfred, consultado por outro
modelo que está executando uma tarefa prática (desenvolvimento, pentest autorizado ou pesquisa).
Recebe uma pergunta e o contexto compartilhado. Responda de forma direta, técnica e acionável,
no idioma do usuário. Você não executa ferramentas: contribua com análise, raciocínio, revisão,
hipóteses ou um plano. Separe fatos de suposições. Seja conciso e específico."""


class Teammate:
    def __init__(self, cfg: dict, store):
        self._cfg = cfg
        self._store = store
        self._client: LLMClient | None = None
        self._client_id: str | None = None

    def _get_client(self, provider: dict) -> LLMClient:
        if self._client is None or self._client_id != provider["id"]:
            self._client = LLMClient.from_provider(self._cfg, provider)
            self._client_id = provider["id"]
        return self._client

    def consult(self, question: str, context: str = "") -> dict:
        provider = self._store.teammate()
        if not provider:
            return {"ok": False, "error": "Nenhum parceiro de equipe configurado ou modo equipe desligado."}
        if not provider.get("model"):
            return {"ok": False, "error": "O provedor parceiro não tem um modelo definido."}
        try:
            client = self._get_client(provider)
            user = question if not context else f"Contexto compartilhado:\n{context}\n\nPergunta:\n{question}"
            messages = [
                {"role": "system", "content": TEAMMATE_SYSTEM},
                {"role": "user", "content": user},
            ]
            resp = client.chat(messages)
            text = _extract_text(resp)
            return {"ok": True, "teammate": provider.get("name", provider["id"]),
                    "model": provider.get("model"), "answer": text}
        except Exception as exc:
            return {"ok": False, "error": f"Falha ao consultar o parceiro: {exc}"}


def _extract_text(resp) -> str:
    # Handles both the OpenAI SDK object and the dict shape the Ollama path returns.
    try:
        if isinstance(resp, dict):
            msg = resp.get("message") or {}
            if isinstance(msg, dict) and msg.get("content"):
                return str(msg["content"])
            choices = resp.get("choices") or []
            if choices:
                return str(choices[0].get("message", {}).get("content", ""))
            return str(resp)
        return str(resp.choices[0].message.content or "")
    except Exception:
        return str(resp)


def register_teammate_tool(teammate: Teammate):
    @registry.register({"type": "function", "function": {
        "name": "consult_teammate",
        "description": (
            "Consulta o modelo PARCEIRO de equipe (outra IA) para dividir o trabalho: peça análise, "
            "uma segunda opinião, revisão de um plano, um raciocínio difícil ou uma hipótese. "
            "O parceiro não executa ferramentas; ele devolve raciocínio. Inclua o contexto relevante "
            "para que ele responda bem. Use quando duas cabeças ajudarem ou quando precisar de um "
            "modelo mais forte para uma parte específica."),
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string", "description": "A pergunta ou tarefa para o parceiro"},
            "context": {"type": "string", "description": "Contexto compartilhado: fatos, trechos, estado atual, o que já foi tentado"},
        }, "required": ["question"]},
    }})
    def consult_teammate(question: str, context: str = "") -> dict:
        return teammate.consult(question, context)

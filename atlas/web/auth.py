"""
Autenticação simples por token compartilhado.

Isso NÃO substitui rodar atrás de uma VPN/tailnet (recomendado no
README). É só a última camada, pra garantir que mesmo que a porta fique
exposta por engano, ninguém sem o token acessa o chat, a tela ou o shell
do agente.
"""
from __future__ import annotations
import secrets

from fastapi import HTTPException, Query, WebSocket, WebSocketException, status
from fastapi import Header


class TokenAuth:
    def __init__(self, token: str):
        self.token = token

    def http_dependency(
        self,
        token: str = Query(default=""),
        authorization: str | None = Header(default=None, convert_underscores=False),
        x_atlas_token: str | None = Header(default=None, alias="X-Atlas-Token"),
    ):
        # Accept token from query param, Authorization header (Bearer), or X-Atlas-Token header
        if token:
            provided = token
        elif x_atlas_token:
            provided = x_atlas_token
        elif authorization and authorization.lower().startswith("bearer "):
            provided = authorization[7:]
        else:
            provided = ""

        if not self.token or not secrets.compare_digest(provided, self.token):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="token inválido")

    async def ws_check(self, websocket: WebSocket) -> bool:
        token = websocket.query_params.get("token", "")
        if not self.token or not secrets.compare_digest(token, self.token):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return False
        return True

from __future__ import annotations

import secrets
import time
from collections.abc import Callable, Generator

import httpx2

from aff.gateway.infrastructure.connectors.manifest import AuthModel
from aff.shared.signing import NONCE_HEADER, SIGNATURE_HEADER, TIMESTAMP_HEADER, sign_request


class BearerAuth(httpx2.Auth):
    def __init__(self, token: str) -> None:
        self._token = token

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request


class ApiKeyHeaderAuth(httpx2.Auth):
    def __init__(self, header: str, key: str) -> None:
        self._header = header
        self._key = key

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:
        request.headers[self._header] = self._key
        yield request


class HmacGatewaySignature(httpx2.Auth):
    """Необязательная привязка к шлюзу в духе mTLS для моков; ядро на неё не полагается."""

    requires_request_body = True

    def __init__(
        self,
        secret: str,
        *,
        service: str,
        clock: Callable[[], float] = time.time,
        nonce: Callable[[], str] = lambda: secrets.token_hex(16),
    ) -> None:
        self._secret = secret
        self._service = service
        self._clock = clock
        self._nonce = nonce

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:
        timestamp = str(int(self._clock()))
        nonce = self._nonce()
        target = request.url.raw_path.decode("ascii")
        request.headers[TIMESTAMP_HEADER] = timestamp
        request.headers[NONCE_HEADER] = nonce
        request.headers[SIGNATURE_HEADER] = sign_request(
            self._secret, self._service, request.method, target, timestamp, nonce, request.content
        )
        yield request


class ChainAuth(httpx2.Auth):
    def __init__(self, *auths: httpx2.Auth) -> None:
        self._auths = auths
        self.requires_request_body = any(a.requires_request_body for a in auths)

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:
        for auth in self._auths:
            flow = auth.auth_flow(request)
            request = next(flow)
            flow.close()
        yield request


def build_auth(
    model: AuthModel, secret: str, *, service: str, signing_secret: str | None = None
) -> httpx2.Auth:
    auth: httpx2.Auth
    if model.type == "bearer":
        auth = BearerAuth(secret)
    else:
        if not model.header:
            raise ValueError("api_key_header auth needs a header name")
        auth = ApiKeyHeaderAuth(model.header, secret)
    return (
        ChainAuth(auth, HmacGatewaySignature(signing_secret, service=service))
        if signing_secret
        else auth
    )

"""Chamadas à API de Orders do Mercado Pago (Checkout Pro). Só fala HTTP: as regras ficam em application/online.py."""
import json
import logging
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://api.mercadopago.com"
RFC3339 = "%Y-%m-%dT%H:%M:%SZ"
logger = logging.getLogger("django.mercadopago")


class GatewayError(Exception):
    """O Mercado Pago recusou ou não respondeu. status None = sem resposta."""

    def __init__(self, status=None, detail=""):
        super().__init__(f"Mercado Pago: {status or 'sem resposta'}")
        self.status, self.detail = status, detail

    @property
    def unauthorized(self):
        return self.status in (401, 403)


def call(token, method, path, body=None, params=None, key=None):
    url = f"{BASE}{path}" + (f"?{urlencode(params)}" if params else "")
    request = Request(url, method=method, data=json.dumps(body).encode() if body is not None else None, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json",
        **({"X-Idempotency-Key": key} if key else {}),
    })
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as error:
        # O corpo explica a recusa e não traz o token
        logger.warning("Mercado Pago %s %s: %s %s", method, path, error.code, detail := error.read(1000).decode(errors="replace"))
        raise GatewayError(error.code, detail) from None
    except (OSError, ValueError) as error:
        logger.warning("Mercado Pago %s %s: %s", method, path, error)
        raise GatewayError() from None


def check_token(token):
    """Uma busca qualquer: só para saber se o token é aceito."""
    now = datetime.now(timezone.utc)
    call(token, "GET", "/v1/orders", params={
        "begin_date": (now - timedelta(days=1)).strftime(RFC3339), "end_date": now.strftime(RFC3339), "limit": 1,
    })


def get_order(token, order_id):
    return call(token, "GET", f"/v1/orders/{order_id}")


def create_order(token, body):
    # A chave impede que uma repetição da mesma chamada crie duas orders
    return call(token, "POST", "/v1/orders", body, key=body["external_reference"])

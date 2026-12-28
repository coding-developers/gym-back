"""Chamadas à API do Mercado Pago. Só fala HTTP: as regras ficam em application/online.py."""
import json
import logging
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://api.mercadopago.com"
logger = logging.getLogger("django.mercadopago")


class GatewayError(Exception):
    """O Mercado Pago recusou ou não respondeu. status None = sem resposta."""

    def __init__(self, status=None):
        super().__init__(f"Mercado Pago: {status or 'sem resposta'}")
        self.status = status

    @property
    def unauthorized(self):
        return self.status in (401, 403)


def call(token, method, path, body=None, params=None):
    url = f"{BASE}{path}" + (f"?{urlencode(params)}" if params else "")
    request = Request(url, method=method, data=json.dumps(body).encode() if body is not None else None, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json",
    })
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as error:
        # O corpo explica a recusa e não traz o token
        logger.warning("Mercado Pago %s %s: %s %s", method, path, error.code, error.read(500))
        raise GatewayError(error.code) from None
    except (OSError, ValueError) as error:
        logger.warning("Mercado Pago %s %s: %s", method, path, error)
        raise GatewayError() from None


def search_payments(token, reference):
    found = call(token, "GET", "/v1/payments/search", params={
        "external_reference": reference, "sort": "date_created", "criteria": "desc",
        "range": "date_created", "begin_date": "NOW-90DAYS", "end_date": "NOW",
    })
    return found.get("results", [])


def get_payment(token, payment_id):
    return call(token, "GET", f"/v1/payments/{payment_id}")


def create_preference(token, body):
    return call(token, "POST", "/checkout/preferences", body)

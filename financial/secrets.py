"""Cifra o que não pode ficar legível no banco nem nos backups. A chave vem de SECRET_KEY."""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _cipher():
    digest = hashlib.sha256(b"gateway-account:" + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(text):
    return _cipher().encrypt(text.encode()).decode()


def decrypt(text):
    """None se a SECRET_KEY mudou: a conta precisa ser conectada de novo."""
    try:
        return _cipher().decrypt(text.encode()).decode()
    except InvalidToken:
        return None

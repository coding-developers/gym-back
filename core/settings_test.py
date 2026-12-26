"""Configuração dos testes: python manage.py test --settings=core.settings_test"""
import os

os.environ.setdefault("SECRET_KEY", "chave-usada-somente-nos-testes-automatizados")
from core.settings import *  # noqa: E402,F401,F403

if os.environ.get("TEST_DB") != "postgres":
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

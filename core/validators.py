import re

from rest_framework import serializers


def clean_document(value):
    return re.sub(r"[^0-9A-Za-z]", "", value or "").upper()


def _check_digit(values, weights):
    rest = sum(v * w for v, w in zip(values, weights)) % 11
    return 0 if rest < 2 else 11 - rest


def is_valid_cpf(cpf):
    if not re.fullmatch(r"\d{11}", cpf) or len(set(cpf)) == 1:
        return False
    digits = [int(c) for c in cpf]
    return all(
        _check_digit(digits[:n], range(n + 1, 1, -1)) == digits[n] for n in (9, 10)
    )


def is_valid_cnpj(cnpj):
    """Aceita o CNPJ numérico e o alfanumérico (letras nas 12 primeiras posições)."""
    if not re.fullmatch(r"[0-9A-Z]{12}\d{2}", cnpj) or len(set(cnpj)) == 1:
        return False
    values = [ord(c) - 48 for c in cnpj]
    weights = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    return (
        _check_digit(values[:12], weights[1:]) == values[12]
        and _check_digit(values[:13], weights) == values[13]
    )


def validate_cpf(value):
    if not value:
        return None
    value = clean_document(value)
    if not is_valid_cpf(value):
        raise serializers.ValidationError("CPF inválido.")
    return value


def validate_cnpj(value):
    value = clean_document(value)
    if not is_valid_cnpj(value):
        raise serializers.ValidationError("CNPJ inválido.")
    return value

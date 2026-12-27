import calendar
from datetime import date


def due_date_in(year, month, day):
    """Dia de vencimento no mês; usa o último dia quando o mês é mais curto (ex.: 31 em fevereiro)."""
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def next_due_date(day, today):
    due = due_date_in(today.year, today.month, day)
    if due < today:
        year, month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        due = due_date_in(year, month, day)
    return due

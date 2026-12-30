"""Relatórios em arquivo: CSV para planilha e PDF para imprimir ou enviar. Os dois saem da mesma descrição."""
import csv
import io
from xml.sax.saxutils import escape

from django.core.files.storage import default_storage
from django.utils import timezone
from PIL import Image as Picture
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import CondPageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from financial.models import METHOD_CHOICES, Entry, ProductTransaction

TITLES = {
    "financeiro": "Financeiro", "inadimplencia": "Inadimplência", "vendas": "Vendas",
    "estoque": "Estoque", "alunos": "Alunos",
}
METHODS = {**dict(METHOD_CHOICES), "nao_informado": "Não informada"}
CATEGORIES = dict(Entry.CATEGORY_CHOICES)
REASONS = dict(ProductTransaction.REASON_CHOICES)
NUMERIC = ("money", "number")
SHARES = {"number": 1, "date": 1, "money": 1.2, "phone": 1.3}  # largura de cada tipo de coluna no PDF


# Cada relatório vira (resumo, tabelas, observação).
# Resumo: (nome, tipo, valor). Tabela: (título, colunas, linhas). Coluna: (nome, campo, tipo ou dicionário de nomes).
def _financeiro(d):
    income, expenses, receivable, payable = d["income"], d["expenses"], d["receivable"], d["payable"]
    return [
        ("Receitas", "money", income["total"]),
        ("Despesas", "money", expenses["total"]),
        ("Saldo", "money", d["balance"]),
        ("Mensalidades recebidas", "money", income["memberships"]),
        ("Vendas recebidas", "money", income["product_sales"]),
        ("Outras receitas", "money", income["other"]),
        ("Compras de estoque", "money", expenses["stock_purchases"]),
        ("Contas pagas", "money", expenses["other"]),
        ("A receber hoje", "money", receivable["memberships"] + receivable["open_sales"] + receivable["other"]),
        ("Mensalidades vencidas hoje", "money", receivable["memberships_overdue"]),
        ("A pagar hoje", "money", payable["total"]),
        ("Contas vencidas hoje", "money", payable["overdue"]),
    ], [
        ("Mês a mês", [("Mês", "month", "month"), ("Receitas", "income", "money"),
                       ("Despesas", "expenses", "money"), ("Saldo", "balance", "money")], d["by_month"]),
        ("Despesas por categoria", [("Categoria", "category", CATEGORIES), ("Total", "total", "money")],
         d["expenses_by_category"]),
        ("Receitas por forma de pagamento", [("Forma de pagamento", "payment_method", METHODS),
                                             ("Total", "total", "money")], d["income_by_method"]),
    ], "Conta o que foi pago, na data do pagamento."


def _inadimplencia(d):
    return [("Total em atraso", "money", d["total"]), ("Alunos em atraso", "number", d["students"])], [
        ("Quem está devendo", [
            ("Aluno", "full_name", "text"), ("Telefone", "phone_number", "phone"), ("Cobranças", "charges", "number"),
            ("Mais antiga", "oldest_due_date", "date"), ("Dias de atraso", "days_late", "number"),
            ("Total", "total", "money")], d["rows"]),
    ], ""


def _vendas(d):
    return [
        ("Total vendido", "money", d["total"]), ("Vendas", "number", d["sales"]),
        ("Descontos dados", "money", d["discounts"]),
    ], [
        ("Por produto", [
            ("Produto", "product_name", "text"), ("Quantidade", "quantity", "number"), ("Vendido", "revenue", "money"),
            ("Custo", "cost", "money"), ("Lucro", "profit", "money")], d["by_product"]),
        ("Por tipo de produto", [("Tipo", "category_name", {None: "Sem tipo"}), ("Quantidade", "quantity", "number"),
                                 ("Vendido", "revenue", "money")], d["by_category"]),
        ("Quem consumiu", [("Nome", "full_name", "text"), ("Compras", "purchases", "number"),
                           ("Total", "total", "money")], d["by_customer"]),
    ], ("O total inclui o que está na conta dos alunos. O lucro aparece só quando todas as vendas do produto tinham "
        "custo cadastrado, e não desconta o desconto geral da venda.")


def _estoque(d):
    return [
        ("Estoque a preço de custo", "money", d["value_at_cost"]),
        ("Estoque a preço de venda", "money", d["value_at_price"]),
    ], [
        ("Repor", [("Produto", "name", "text"), ("Estoque", "stock", "number"), ("Mínimo", "min_stock", "number")],
         d["low_stock"]),
        ("Saídas do período por motivo", [("Motivo", "reason", REASONS), ("Quantidade", "quantity", "number"),
                                          ("Total", "total", "money")], d["outputs_by_reason"]),
    ], ""


def _alunos(d):
    return [
        ("Alunos ativos", "number", d["active_students"]), ("Novos no período", "number", d["new_students"]),
        ("Matrículas canceladas no período", "number", d["cancelled_enrollments"]),
        ("Receita mensal prevista", "money", d["expected_monthly_revenue"]),
        ("Descontos por mês", "money", d["monthly_discounts"]),
    ], [
        ("Por modalidade", [
            ("Modalidade", "name", "text"), ("Alunos", "students", "number"), ("Limite", "max_capacity", "number"),
            ("Descontos", "discounts", "money"), ("Receita prevista", "expected_revenue", "money")], d["by_modality"]),
    ], ""


DESCRIBE = {
    "financeiro": _financeiro, "inadimplencia": _inadimplencia, "vendas": _vendas,
    "estoque": _estoque, "alunos": _alunos,
}


def describe(name, data, gyms):
    """`gyms`: {id: nome}. Com mais de uma academia, a tabela que sabe de qual é a linha ganha essa coluna."""
    summary, tables, note = DESCRIBE[name](data)
    if len(gyms) > 1:
        tables = [
            (title, [columns[0], ("Academia", "gym_id", gyms), *columns[1:]], rows)
            if rows and "gym_id" in rows[0] else (title, columns, rows)
            for title, columns, rows in tables
        ]
    return summary, tables, note


def period_label(name, start, end):
    if name == "inadimplencia":
        return f"Situação em {timezone.localdate():%d/%m/%Y}"
    if start and end:
        return f"{start:%d/%m/%Y} a {end:%d/%m/%Y}"
    return f"A partir de {start:%d/%m/%Y}" if start else f"Até {end:%d/%m/%Y}"


def _plain(kind, value):
    """Texto comum aos dois formatos; dinheiro e número ficam para cada um."""
    if isinstance(kind, dict):
        return str(kind.get(value, value or ""))
    if value is None:
        return ""
    if kind == "date":
        return f"{value:%d/%m/%Y}"
    if kind == "month":
        return "/".join(reversed(value.split("-")))
    return str(value)


def _for_sheet(kind, value):
    """Dinheiro com vírgula e sem R$, para a planilha somar; texto nunca vira fórmula."""
    text = _plain(kind, value)
    if kind == "money":
        return f"{value:.2f}".replace(".", ",") if value is not None else ""
    if kind == "number":
        return text
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _for_page(kind, value):
    if value is None and kind in NUMERIC:
        return "—"
    if kind == "money":
        amount = f"{abs(value):,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
        return f"{'-' if value < 0 else ''}R$\u00a0{amount}"
    text = _plain(kind, value) or "—"
    return text.replace(" ", "\u00a0") if kind == "phone" else text


def to_csv(name, period, gyms, summary, tables, note):
    output = io.StringIO()
    output.write("\ufeff")  # acentos corretos no Excel
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["Relatório", TITLES[name]])
    writer.writerow(["Academia", _for_sheet("text", ", ".join(gyms.values()))])
    writer.writerow(["Período", period])
    writer.writerows([[], ["Resumo"]])
    writer.writerows([label, _for_sheet(kind, value)] for label, kind, value in summary)
    for title, columns, rows in tables:
        writer.writerows([[], [title], [label for label, _, _ in columns]])
        writer.writerows([_for_sheet(kind, row[field]) for _, field, kind in columns] for row in rows)
    if note:
        writer.writerows([[], [note]])
    return output.getvalue().encode("utf-8")


INK, MUTED, LINE, SOFT = (colors.HexColor(c) for c in ("#151617", "#5C6164", "#E0E2E3", "#F2F3F3"))
ACCENT = "#D92B1C"
MARGIN, HEADER = 16 * mm, 26 * mm
WIDTH = A4[0] - 2 * MARGIN


def _style(size, color=INK, bold=False, **extra):
    return ParagraphStyle("p", fontName="Helvetica-Bold" if bold else "Helvetica", fontSize=size,
                          leading=size * 1.3, textColor=color, splitLongWords=1, **extra)


H1, H2, BODY, SMALL = _style(20, bold=True), _style(12, bold=True, spaceBefore=16, spaceAfter=6), _style(9), _style(8, MUTED)
RIGHT, HEAD, HEAD_RIGHT = _style(9, alignment=TA_RIGHT), _style(8, MUTED, True), _style(8, MUTED, True, alignment=TA_RIGHT)
VALUE = _style(12, bold=True)


def _text(value, style):
    return Paragraph(escape(str(value)), style)


def _logo(path):
    """Só abre imagem guardada pelo próprio sistema; sem ela, o cabeçalho leva apenas o nome."""
    name = path[path.find("imagens/"):] if "imagens/" in (path or "") else ""
    try:
        with default_storage.open(name) as file:
            return ImageReader(Picture.open(file).convert("RGBA")) if name else None
    except Exception:
        return None


def _summary_table(summary):
    cells = [[_text(label, SMALL), _text(_for_page(kind, value), VALUE)] for label, kind, value in summary]
    while len(cells) % 3:
        cells.append("")
    table = Table([cells[i:i + 3] for i in range(0, len(cells), 3)], colWidths=[WIDTH / 3] * 3)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("INNERGRID", (0, 0), (-1, -1), 1, colors.white),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    return table


def _data_table(columns, rows):
    right = [kind in NUMERIC if isinstance(kind, str) else False for _, _, kind in columns]
    # A primeira coluna leva nomes: fica com mais espaço
    shares = [2] + [SHARES.get(kind, 1.3) if isinstance(kind, str) else 1.3 for _, _, kind in columns[1:]]
    body = [[_text(label, HEAD_RIGHT if r else HEAD) for (label, _, _), r in zip(columns, right)]]
    for row in rows:
        body.append([_text(_for_page(kind, row[field]), RIGHT if r else BODY)
                     for (_, field, kind), r in zip(columns, right)])
    table = Table(body, colWidths=[WIDTH * share / sum(shares) for share in shares], repeatRows=1)
    table.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, 0), 1, INK), ("LINEBELOW", (0, 1), (-1, -1), .5, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def to_pdf(name, period, gyms, summary, tables, note, brand):
    """`brand`: nome, logo e cor do cliente, para o arquivo sair com a marca dele."""
    logo, issued = _logo(brand["logo"]), timezone.localtime()

    def frame(canvas, document):
        canvas.saveState()
        width, height = A4
        canvas.setFillColor(INK)
        canvas.rect(0, height - HEADER, width, HEADER, stroke=0, fill=1)
        canvas.setFillColor(colors.HexColor(brand["accent"] or ACCENT))
        canvas.rect(0, height - HEADER - 1.2 * mm, width, 1.2 * mm, stroke=0, fill=1)
        x = MARGIN
        if logo:
            w, h = logo.getSize()
            scale = min(40 * mm / w, 14 * mm / h)
            canvas.drawImage(logo, x, height - HEADER / 2 - h * scale / 2, w * scale, h * scale, mask="auto")
            x += w * scale + 5 * mm
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 14)
        canvas.drawString(x, height - HEADER / 2 - 5, brand["name"][:60])
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(MARGIN, 10 * mm, f"Emitido em {issued:%d/%m/%Y às %H:%M}")
        canvas.drawRightString(width - MARGIN, 10 * mm, f"Página {document.page}")
        canvas.restoreState()

    names = ", ".join(gyms.values())
    story = [_text(f"Relatório: {TITLES[name]}", H1), Spacer(1, 3), _text(period, BODY),
             _text(names, SMALL), Spacer(1, 10), _summary_table(summary)]
    for title, columns, rows in tables:
        # Título e começo da tabela na mesma página; o resto da tabela pode continuar na seguinte
        story += [CondPageBreak(35 * mm), _text(title, H2), _data_table(columns, rows) if rows else _text("Nada no período.", SMALL)]
    if note:
        story += [Spacer(1, 12), _text(note, SMALL)]
    output = io.BytesIO()
    # O reportlab afasta o conteúdo 6 pontos da margem
    SimpleDocTemplate(
        output, pagesize=A4, leftMargin=MARGIN - 6, rightMargin=MARGIN - 6, topMargin=HEADER + 9 * mm, bottomMargin=18 * mm,
        title=f"Relatório: {TITLES[name]}", author=brand["name"],
    ).build(story, onFirstPage=frame, onLaterPages=frame)
    return output.getvalue()

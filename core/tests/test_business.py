import io
import tempfile
from datetime import date, datetime, timedelta, timezone as tz
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from PIL import Image

from core.validators import is_valid_cnpj, is_valid_cpf
from financial.models import Payment, ProductTransaction
from gym.dates import due_date_in, next_due_date
from products.models import Product

from .base import CNPJ_A, CNPJ_C, ApiTest


class RulesTest(SimpleTestCase):
    def test_short_months(self):
        self.assertEqual(due_date_in(2027, 2, 31), date(2027, 2, 28))
        self.assertEqual(next_due_date(31, date(2027, 2, 10)), date(2027, 2, 28))
        self.assertEqual(next_due_date(5, date(2026, 12, 26)), date(2027, 1, 5))

    def test_documents(self):
        self.assertTrue(is_valid_cpf("52998224725"))
        self.assertFalse(is_valid_cpf("52998224724"))
        self.assertFalse(is_valid_cpf("11111111111"))
        self.assertTrue(is_valid_cnpj("11222333000181"))
        self.assertTrue(is_valid_cnpj(CNPJ_C))  # exemplo oficial do CNPJ alfanumérico
        self.assertFalse(is_valid_cnpj("11222333000182"))


class CompanyTest(ApiTest):
    def test_registration(self):
        self.assertIn("CNPJ", self.denied(self.post(self.ana, "companies/", {
            "name": "x", "email": "g@t.com", "document": "123"})))
        self.denied(self.post(self.ana, "companies/", {"name": "x", "email": "g@t.com", "document": CNPJ_A}))
        row = self.ok(self.ana.get(f"/api/companies/{self.gym}/"))
        self.assertEqual((row["document"], row["state"], row["status"]), ("11222333000181", "PE", "active"))
        self.assertEqual(len(self.ok(self.ana.get("/api/companies/"))), 2)

    def test_image_upload(self):
        def image(fmt="PNG"):
            file = io.BytesIO()
            Image.new("RGB", (20, 20), "red").save(file, fmt)
            file.name = "logo.png"
            file.seek(0)
            return file

        with tempfile.TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            url = self.ok(self.ana.post("/api/uploads/", {"file": image()}))["url"]
            self.assertTrue(url.endswith(".webp"))
            self.denied(self.ana.post("/api/uploads/", {"file": io.BytesIO(b"<script>")}))
            self.denied(self.ana.post("/api/uploads/", {"file": image("GIF")}))
        self.ok(self.patch(self.ana, f"companies/{self.gym}/", {"logo": url}))


GROUP = {"name": "Noite", "weekdays": ["qua", "seg"], "start_time": "19:00", "end_time": "20:00"}


class ModalityTest(ApiTest):
    def test_groups(self):
        teacher = self.new_staff(self.ana, "prof@t.com", [])
        outsider = self.new_staff(self.ana, "fora@t.com", [], gym=self.gym2)
        self.denied(self.post(self.ana, "modalities/", {"gym_id": self.gym, "name": "x", "class_groups": [
            {**GROUP, "teacher_id": outsider["user_id"]}]}))
        self.denied(self.post(self.ana, "modalities/", {"gym_id": self.gym, "name": "x", "class_groups": [
            {**GROUP, "end_time": "18:00"}]}))
        row = self.new_modality(class_groups=[
            {**GROUP, "teacher_id": teacher["user_id"], "max_capacity": 1},
            {**GROUP, "name": "Manhã", "weekdays": ["sab"], "start_time": "08:00", "end_time": "09:00"},
        ])
        self.assertEqual(row["weekdays"], ["seg", "qua", "sab"])
        morning, night = row["class_groups"]
        self.assertEqual(night["teacher_name"], "prof@t.com")

        student = self.new_student(enrollments=[{"modality_id": row["id"], "class_group_id": night["id"]}])
        full = {"gym_id": self.gym, "full_name": "y",
                "enrollments": [{"modality_id": row["id"], "class_group_id": night["id"]}]}
        self.assertIn("vagas", self.denied(self.post(self.ana, "students/", full)))
        self.assertEqual(len(self.ok(self.ana.get("/api/students/"))), 1)  # nada criado pela metade
        self.assertEqual(self.ok(self.ana.get("/api/modalities/"))[0]["class_groups"][1]["enrolled"], 1)
        # Turma com aluno não some; editar por PATCH mantém as demais
        url = f"modalities/{row['id']}/"
        self.denied(self.patch(self.ana, url, {"class_groups": [{"id": morning["id"]}]}))
        self.denied(self.patch(self.ana, url, {"class_groups": [{"name": "sem horário"}]}))
        self.denied(self.ana.delete(f"/api/{url}"))
        groups = self.ok(self.patch(self.ana, url, {"class_groups": [{"id": night["id"], "name": "Noturna"}]}))
        self.assertEqual([g["name"] for g in groups["class_groups"]], ["Noturna"])
        self.assertEqual(len(self.ok(self.ana.get(f"/api/students/?class_group_id={night['id']}"))), 1)
        self.ok(self.ana.delete(f"/api/students/{student['id']}/"))
        self.ok(self.ana.delete(f"/api/{url}"))


class StudentTest(ApiTest):
    def test_registration_rules(self):
        base = {"gym_id": self.gym, "full_name": "x"}
        child = f"{timezone.localdate().year - 8}-01-01"
        self.denied(self.post(self.ana, "students/", {**base, "date_of_birth": child}))
        self.denied(self.post(self.ana, "students/", {**base, "document": "123.456.789-00"}))
        self.denied(self.post(self.ana, "students/", {**base, "day_of_payment": 45}))
        self.denied(self.post(self.ana, "students/", {**base, "email": "a@t.com", "password": "abc"}))
        self.denied(self.post(self.ana, "students/", {**base, "modality_ids": [999]}))
        self.new_student(date_of_birth=child, guardian_name="Mãe")
        self.new_student(day_of_payment=31)
        modality = self.new_modality()
        for value, kind in (("101", "percent"), ("-1", "fixed")):
            self.denied(self.post(self.ana, "students/", {**base, "enrollments": [
                {"modality_id": modality["id"], "discount_type": kind, "discount_value": value}]}))

    def test_old_panel_contract(self):
        """O painel atual manda modality_ids repetidos, level e status_payment por /users/."""
        modality = self.new_modality()
        row = self.ok(self.post(self.ana, "users/", {
            "gym_id": self.gym, "full_name": "x", "level": "client", "status_payment": "active",
            "email": "Aluno@T.com", "password": "", "modality_ids": [modality["id"], modality["id"]]}))
        self.assertEqual((row["modalities"], row["email"]), ([modality["id"]], "aluno@t.com"))
        self.assertEqual(self.ok(self.patch(self.ana, f"users/{row['id']}/", {"modality_ids": []}))["modalities"], [])
        self.new_staff(self.ana, "f@t.com", [])
        self.assertEqual({u["level"] for u in self.ok(self.ana.get("/api/users/"))}, {"client", "personal"})
        page = self.ana.get("/api/users/?page=1&limit=1").json()
        self.assertEqual((len(page["data"]), page["metadata"]["total_results"]), (1, 2))

    def test_enrollment_keeps_discount_and_reactivates(self):
        modality = self.new_modality(max_capacity=1)
        student = self.new_student(enrollments=[{
            "modality_id": modality["id"], "discount_type": "percent", "discount_value": "50", "graduation": "Azul"}])
        enrollment = student["enrollments"][0]["id"]
        self.ok(self.patch(self.ana, f"users/{student['id']}/", {"modality_ids": [modality["id"]]}))
        self.assertEqual(self.ok(self.ana.get(f"/api/enrollments/{enrollment}/"))["discount_value"], "50.00")
        self.ok(self.ana.delete(f"/api/enrollments/{enrollment}/"))
        self.assertEqual(self.ok(self.ana.get(f"/api/enrollments/{enrollment}/"))["status"], "cancelled")
        other = self.new_student(modality_ids=[modality["id"]])
        body = {"user": student["id"], "modality_id": modality["id"]}
        self.assertIn("vagas", self.denied(self.post(self.ana, "enrollments/", body)))
        self.ok(self.ana.delete(f"/api/students/{other['id']}/"))
        row = self.ok(self.post(self.ana, "enrollments/", body))
        self.assertEqual((row["id"], row["status"], row["graduation"]), (enrollment, "active", "Azul"))


class BillingTest(ApiTest):
    def setUp(self):
        super().setUp()
        self.modality = self.new_modality()
        self.month = timezone.localdate().replace(day=1)

    def charge(self, **enrollment):
        student = self.new_student(day_of_payment=31, enrollments=[{
            "modality_id": self.modality["id"], "start_date": str(self.month), **enrollment}])
        self.ok(self.post(self.ana, "payments/generate/"))
        return student, self.ok(self.ana.get(f"/api/payments/?user_id={student['id']}"))

    def test_discounts_and_no_duplicates(self):
        _, [row] = self.charge(discount_type="percent", discount_value="15")
        self.assertEqual((row["amount"], row["discount"]), ("170.00", "30.00"))
        _, [row] = self.charge(discount_type="fixed", discount_value="50")
        self.assertEqual(row["amount"], "150.00")
        self.assertEqual(row["due_date"], str(due_date_in(self.month.year, self.month.month, 31)))
        _, rows = self.charge(discount_type="percent", discount_value="100")
        self.assertEqual(rows, [])
        self.assertEqual(self.ok(self.post(self.ana, "payments/generate/"))["created"], 0)
        # Cobrança cancelada não volta, e mês anterior à matrícula não é cobrado
        self.ok(self.ana.delete(f"/api/payments/{row['id']}/"))
        self.assertEqual(self.ok(self.post(self.ana, "payments/generate/"))["created"], 0)
        self.assertEqual(self.ok(self.post(self.ana, "payments/generate/", {"month": "2020-01"}))["created"], 0)
        self.denied(self.post(self.ana, "payments/generate/", {"month": "2020-13"}))

    def test_pay_updates_student_and_period_report(self):
        student, [row] = self.charge()
        today = timezone.localdate()
        self.ok(self.post(self.ana, f"payments/{row['id']}/pay/", {"payment_method": "pix"}))
        self.denied(self.post(self.ana, f"payments/{row['id']}/pay/", {"payment_method": "pix"}))
        data = self.ok(self.ana.get(f"/api/students/{student['id']}/"))
        self.assertEqual(data["last_date_payment"], str(today))
        self.assertGreater(data["next_date_payment"], row["due_date"])
        url = f"/api/payments/summary/?start_date={today}&end_date={today}"
        self.assertEqual(self.ok(self.ana.get(url))["income"]["memberships"], 200)
        self.denied(self.patch(self.ana, f"payments/{row['id']}/", {"amount": "1"}))
        self.ok(self.post(self.ana, f"payments/{row['id']}/reopen/"))
        self.assertEqual(self.ok(self.ana.get(url))["income"]["memberships"], 0)

    def test_old_panel_marks_as_paid_by_patch(self):
        student, [row] = self.charge()
        # O painel envia user_id errado ao editar: a cobrança não pode trocar de aluno
        data = self.ok(self.patch(self.ana, f"payments/{row['id']}/", {"status": "paid", "user_id": 999}))
        self.assertEqual((data["status"], data["user_id"]), ("paid", student["id"]))
        self.assertIsNotNone(data["paid_at"])

    def test_overdue(self):
        student, [row] = self.charge()
        Payment.objects.filter(pk=row["id"]).update(due_date=timezone.localdate() - timedelta(days=5))
        self.assertEqual(self.ok(self.ana.get("/api/payments/?status=overdue"))[0]["status"], "overdue")
        self.assertEqual(self.ok(self.ana.get("/api/payments/?status=pending")), [])
        self.assertEqual(self.ok(self.ana.get("/api/students/?overdue=true"))[0]["status_payment"], "overdue")
        report = self.ok(self.ana.get("/api/reports/inadimplencia/"))
        self.assertEqual((report["rows"][0]["days_late"], report["students"]), (5, 1))

    def test_invalid_values(self):
        student = self.new_student()
        body = {"gym_id": self.gym, "user_id": student["id"], "amount": "-5"}
        self.denied(self.post(self.ana, "payments/", body))
        self.denied(self.ana.get("/api/payments/summary/?start_date=abc"))
        self.denied(self.ana.get("/api/payments/summary/?start_date=2026-02-31"))
        self.denied(self.ana.get("/api/reports/financeiro/?gym_id=abc"))


class SaleTest(ApiTest):
    def stock(self, pk):
        return Product.objects.get(pk=pk).stock

    def sell(self, items, **extra):
        return self.post(self.ana, "sales/", {
            "gym_id": self.gym, "payment_method": "pix",
            "items": [{"product_id": p, "quantity": q} for p, q in items], **extra})

    def test_sale_stock_and_cancel(self):
        water, shirt = self.new_product(), self.new_product(name="Camisa", price="80", cost_price=None)
        sale = self.ok(self.sell([(water["id"], 2), (shirt["id"], 1)], discount="10"))
        self.assertEqual((sale["total"], self.stock(water["id"])), ("80.00", 8))
        # Falha em um item desfaz a venda inteira
        self.assertIn("insuficiente", self.denied(self.sell([(water["id"], 1), (shirt["id"], 50)])))
        self.assertEqual(self.stock(water["id"]), 8)
        for bad in ([(water["id"], 0)], [(water["id"], -1)], [(999, 1)], []):
            self.denied(self.sell(bad))
        self.denied(self.sell([(water["id"], 1)], discount="99"))
        self.assertEqual(self.stock(water["id"]), 8)
        self.ok(self.ana.delete(f"/api/products/{shirt['id']}/"))
        self.ok(self.ana.delete(f"/api/sales/{sale['id']}/"))
        self.assertEqual((self.stock(water["id"]), self.stock(shirt["id"])), (10, 10))
        self.denied(self.ana.delete(f"/api/sales/{sale['id']}/"))
        self.assertEqual(self.ok(self.ana.get("/api/payments/summary/"))["income"]["product_sales"], 0)

    def test_tab_of_a_student(self):
        product, student = self.new_product(), self.new_student()
        items = [(product["id"], 3)]
        self.denied(self.sell(items, status="open"))
        sale = self.ok(self.sell(items, status="open", customer_id=student["id"]))
        self.assertEqual(sale["customer"], "Aluno")
        report = self.ok(self.ana.get("/api/reports/financeiro/"))
        self.assertEqual((Decimal(str(report["receivable"]["open_sales"])), report["income"]["product_sales"]), (15, 0))
        self.ok(self.post(self.ana, f"sales/{sale['id']}/pay/", {"payment_method": "cash"}))
        self.denied(self.post(self.ana, f"sales/{sale['id']}/pay/", {"payment_method": "cash"}))
        report = self.ok(self.ana.get("/api/reports/vendas/"))
        self.assertEqual(report["by_customer"][0]["full_name"], "Aluno")
        self.assertEqual(Decimal(str(report["by_product"][0]["profit"])), 9)

    def test_plain_outputs_are_not_revenue(self):
        product, student = self.new_product(), self.new_student()
        body = {"gym_id": self.gym, "product_id": product["id"], "type": "saida", "quantity": 4}
        row = self.ok(self.post(self.ana, "product-transactions/", {**body, "reason": "consumo", "user_id": student["id"]}))
        self.assertEqual((row["user_name"], row["product_name"], self.stock(product["id"])), ("Aluno", "Água", 6))
        self.ok(self.post(self.ana, "product-transactions/", {**body, "quantity": 1}))
        self.denied(self.post(self.ana, "product-transactions/", {**body, "reason": "venda"}))
        self.denied(self.post(self.ana, "product-transactions/", {**body, "quantity": 99}))
        self.assertEqual(self.ok(self.ana.get("/api/payments/summary/"))["income"]["total"], 0)
        url = f"/api/product-transactions/{row['id']}/"
        self.assertEqual((self.ana.delete(url).status_code, self.ana.patch(url, {}).status_code), (403, 403))

    def test_stock_edit_in_product_form_is_recorded(self):
        product = self.new_product(sku="A1")
        self.ok(self.patch(self.ana, f"products/{product['id']}/", {"stock": 3}))
        self.assertEqual(self.stock(product["id"]), 3)
        self.assertEqual(ProductTransaction.objects.filter(reason="ajuste").count(), 2)
        self.denied(self.post(self.ana, "products/", {"gym_id": self.gym, "name": "x", "price": "1", "sku": "A1"}))
        self.new_product(gym=self.gym2, sku="A1")


class ReportTest(ApiTest):
    def test_full_cash_flow(self):
        product = self.new_product(stock=0)
        self.ok(self.post(self.ana, "product-transactions/", {
            "gym_id": self.gym, "product_id": product["id"], "type": "entrada", "quantity": 10, "unit_price": "3"}))
        self.ok(self.post(self.ana, "sales/", {"gym_id": self.gym, "payment_method": "pix",
                "items": [{"product_id": product["id"], "quantity": 10}]}))
        for kind, amount, status in (("receita", "100", "paid"), ("despesa", "40", "paid"), ("despesa", "500", "pending")):
            self.ok(self.post(self.ana, "entries/", {"gym_id": self.gym, "type": kind, "category": "aluguel",
                    "description": "=x", "amount": amount, "status": status, "payment_method": "pix"}))
        data = self.ok(self.ana.get("/api/reports/financeiro/"))
        self.assertEqual(
            [Decimal(str(v)) for v in (data["income"]["total"], data["expenses"]["total"], data["balance"], data["payable"]["total"])],
            [150, 70, 80, 500])
        self.assertEqual(Decimal(str(data["by_month"][0]["balance"])), 80)
        self.assertEqual(Decimal(str(data["income_by_method"][0]["total"])), 150)
        other = self.ok(self.ana.get(f"/api/reports/financeiro/?gym_id={self.gym2}"))
        self.assertEqual(Decimal(str(other["balance"])), 0)
        self.assertEqual(len(self.ok(self.ana.get("/api/payments/transactions/"))["entries"]), 3)

    def test_all_reports_and_files(self):
        modality = self.new_modality()
        student = self.new_student(full_name="José <b>Ávila & Cia", enrollments=[
            {"modality_id": modality["id"], "discount_type": "fixed", "discount_value": "20"}])
        self.new_product(name="=HYPERLINK()", stock=0)
        self.ok(self.post(self.ana, "payments/", {
            "gym_id": self.gym, "user_id": student["id"], "amount": "1234.5", "due_date": "2026-01-10"}))
        students = self.ok(self.ana.get("/api/reports/alunos/"))
        self.assertEqual(Decimal(str(students["expected_monthly_revenue"])), 180)
        for name in ("financeiro", "inadimplencia", "vendas", "estoque", "alunos"):
            with self.subTest(name):
                self.ok(self.ana.get(f"/api/reports/{name}/"))
                sheet = self.ana.get(f"/api/reports/{name}/?export=csv")
                self.assertIn("text/csv", sheet["Content-Type"])
                self.assertIn("Resumo", sheet.content.decode())
                page = self.ana.get(f"/api/reports/{name}/?export=pdf")
                self.assertEqual(page["Content-Type"], "application/pdf")
                self.assertIn(f"relatorio-{name}.pdf", page["Content-Disposition"])
                self.assertTrue(page.content.startswith(b"%PDF"))
        self.assertIn("'=HYPERLINK", self.ana.get("/api/reports/estoque/?export=csv").content.decode())
        late = self.ana.get("/api/reports/inadimplencia/?export=csv").content.decode()
        self.assertIn("Aluno;Academia;Telefone;Cobranças;Mais antiga;Dias de atraso;Total", late)
        self.assertIn(";1;10/01/2026;", late)
        self.assertIn(";1234,50", late)
        self.assertNotIn("Academia;Telefone", self.ana.get(
            f"/api/reports/inadimplencia/?export=csv&gym_id={self.gym}").content.decode())
        self.denied(self.ana.get("/api/reports/alunos/?export=doc"))
        self.denied(self.ana.get("/api/reports/nada/"), 404)

    def test_report_files_respect_permission(self):
        self.new_staff(self.ana, "sem@t.com", ["alunos.ver"])
        staff = self.login("sem@t.com")
        for kind in ("csv", "pdf"):
            self.denied(staff.get(f"/api/reports/financeiro/?export={kind}"), 403)

    def test_long_pdf_starts_on_first_page(self):
        from financial.application import exports

        rows = [{"gym_id": 1, "full_name": f"Aluno {i}", "phone_number": "(81) 99999-0000", "charges": 1,
                 "oldest_due_date": date(2026, 1, 10), "days_late": 5, "total": Decimal("10")} for i in range(60)]
        data = {"total": Decimal("600"), "students": 60, "rows": rows}
        flowables = []
        with patch.object(exports, "SimpleDocTemplate") as document:
            document.return_value.build.side_effect = lambda story, **_: flowables.extend(story)
            exports.to_pdf("inadimplencia", "hoje", {1: "Centro"}, *exports.describe("inadimplencia", data, {1: "Centro"}),
                           {"name": "Rede", "logo": "", "accent": ""})
        self.assertFalse([f for f in flowables if f.getKeepWithNext()])

    def test_report_pdf_survives_missing_logo(self):
        from tenants.models import Tenant

        Tenant.objects.update(logo="/media/imagens/" + "0" * 32 + ".webp", accent="#1F63C6")
        self.assertTrue(self.ana.get("/api/reports/alunos/?export=pdf").content.startswith(b"%PDF"))

    def test_lists_do_not_query_per_row(self):
        modality = self.new_modality()

        def cost(url):
            from django.db import connection
            from django.test.utils import CaptureQueriesContext

            with CaptureQueriesContext(connection) as queries:
                self.ok(self.ana.get(url))
            return len(queries)

        def fill(n):
            for i in range(n):
                self.new_student(modality_ids=[modality["id"]])
                self.new_staff(self.ana, f"{timezone.now().timestamp()}{i}@t.com", [])
                self.new_product()
            self.ok(self.post(self.ana, "payments/generate/"))

        urls = [f"/api/{u}/" for u in ("students", "users", "staff", "products", "payments", "modalities", "product-transactions")]
        fill(2)
        before = [cost(u) for u in urls]
        fill(6)
        self.assertEqual(before, [cost(u) for u in urls])

    def test_day_changes_at_local_midnight(self):
        # 23h em Recife/São Paulo ainda é o mesmo dia, embora em UTC já seja o seguinte
        with patch("django.utils.timezone.now", return_value=datetime(2027, 1, 1, 2, tzinfo=tz.utc)):
            self.assertEqual(timezone.localdate(), date(2026, 12, 31))

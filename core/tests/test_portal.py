from contextlib import contextmanager
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from financial import mercadopago as mp
from financial.models import Checkout, GatewayAccount, OnlinePayment, Payment
from gym.models import Graduation, User

from .base import PASSWORD, ApiTest

TOKEN = "APP_USR-1234567890-abcdef-9876"
ORIGIN = {"HTTP_X_PANEL_ORIGIN": "https://ana.t.com"}


class FakeMercadoPago:
    """Responde como a API: guarda as páginas criadas e os pagamentos feitos."""

    def __init__(self):
        self.preferences, self.payments, self.down = [], {}, None

    def __call__(self, token, method, path, body=None, params=None):
        if self.down or token != TOKEN:
            raise mp.GatewayError(self.down if self.down != "rede" else None) if self.down else mp.GatewayError(401)
        if path == "/checkout/preferences":
            self.preferences.append(body)
            return {"id": "1", "init_point": f"https://mp.test/{body['external_reference']}"}
        if path == "/v1/payments/search":
            return {"results": [p for p in self.payments.values() if p["external_reference"] == params["external_reference"]]}
        found = self.payments.get(path.split("/")[-1])
        if not found:
            raise mp.GatewayError(404)
        return found

    def pay(self, pk, reference=None, amount=180, **extra):
        self.payments[str(pk)] = {
            "id": pk, "status": "approved", "transaction_amount": amount, "currency_id": "BRL", "live_mode": True,
            "external_reference": reference or self.preferences[-1]["external_reference"],
            "payment_type_id": "bank_transfer", "date_approved": "2026-12-20T10:00:00.000-04:00",
            "transaction_amount_refunded": 0, **extra,
        }


@contextmanager
def mercado_pago():
    fake = FakeMercadoPago()
    with patch("financial.mercadopago.call", fake):
        yield fake


class PortalTest(ApiTest):
    def setUp(self):
        super().setUp()
        group = {"name": "Noite", "weekdays": ["seg"], "start_time": "19:00", "end_time": "20:00"}
        self.modality = self.new_modality(class_groups=[group])
        self.lia = self.new_student(
            full_name="Lia", username="lia", password=PASSWORD, notes="segredo da equipe", enrollments=[{
                "modality_id": self.modality["id"], "class_group_id": self.modality["class_groups"][0]["id"],
                "graduation": "Branca", "start_date": "2026-02-01", "discount_type": "percent", "discount_value": "10"}])
        self.other = self.new_student(full_name="Leo", email="leo@t.com", password=PASSWORD)
        self.ok(self.post(self.ana, "payments/generate/"))
        self.student, self.leo = self.login("lia"), self.login("leo@t.com")
        self.charge = self.ok(self.student.get("/api/me/payments/"))[0]
        self.enrollment = self.lia["enrollments"][0]["id"]

    def connect(self, **extra):
        return self.post(self.ana, f"gateway/{self.gym}/", {"access_token": TOKEN, **extra})

    def checkout(self, client=None):
        return (client or self.student).post(f"/api/me/payments/{self.charge['id']}/checkout/", **ORIGIN)

    def notify(self, fake, pk, reference=None):
        reference = reference or fake.preferences[-1]["external_reference"]
        return self.post(APIClient(), f"webhooks/mercadopago/{reference}/", {"type": "payment", "data": {"id": str(pk)}})

    def status(self):
        return self.ok(self.ana.get(f"/api/payments/{self.charge['id']}/"))["status"]

    def reviews(self, client=None):
        return self.ok((client or self.ana).get("/api/online-payments/review/"))

    # --- dados do aluno ---

    def test_sees_only_own_data(self):
        me = self.ok(self.student.get("/api/me/"))
        self.assertEqual((me["full_name"], me["gym"]["name"], me["online_payment"]), ("Lia", "Ana Centro", False))
        self.assertNotIn("segredo", str(me))
        row = me["enrollments"][0]
        self.assertEqual((row["modality"], row["price"], row["group"]["name"]), ("Jiu-jitsu", 180.0, "Noite"))
        self.assertEqual([g["name"] for g in row["graduations"]], ["Branca"])
        self.assertEqual((self.charge["amount"], self.charge["started"]), ("180.00", False))
        product = self.new_product()
        self.ok(self.post(self.ana, "sales/", {
            "gym_id": self.gym, "customer_id": self.lia["id"], "status": "open",
            "items": [{"product_id": product["id"], "quantity": 2}]}))
        self.assertEqual(self.ok(self.student.get("/api/me/purchases/"))[0]["items"][0]["product_name"], "Água")
        for url in ("payments", "purchases"):
            self.assertEqual(self.ok(self.leo.get(f"/api/me/{url}/")), [])
        self.denied(self.ana.get("/api/me/"), 403)
        self.denied(APIClient().get("/api/me/"), 401)

    def test_changes_only_contact(self):
        self.ok(self.patch(self.student, "me/", {
            "phone_number": "(81) 99999-8888", "full_name": "Outra", "email": "x@t.com", "username": "x",
            "gym_id": self.gym2, "level": "admin", "day_of_payment": 31, "tenant_id": 99, "status": "inactive"}))
        after = User.objects.get(pk=self.lia["id"])
        self.assertEqual(after.phone_number, "(81) 99999-8888")
        self.assertEqual((after.full_name, after.email, after.username, after.gym_id, after.level, after.day_of_payment, after.status),
                         ("Lia", None, "lia", self.gym, "client", None, "active"))

    def test_access_needs_a_login(self):
        self.assertTrue(self.lia["has_access"])
        self.assertFalse(self.new_student()["has_access"])
        base = {"gym_id": self.gym, "full_name": "x"}
        self.assertIn("username", self.post(self.ana, "students/", {**base, "password": PASSWORD}).json()["errors"])
        self.assertIn("username", self.post(self.ana, "students/", {**base, "username": "LIA"}).json()["errors"])
        self.ok(self.post(self.beto, "students/", {"gym_id": self.gym_beto, "full_name": "x", "username": "lia"}))

    # --- faixa ---

    def test_teacher_promotes(self):
        self.new_staff(self.ana, "prof@t.com", ["alunos.ver", "alunos.graduar"])
        self.new_staff(self.ana, "rec@t.com", ["alunos.ver"])
        teacher, url = self.login("prof@t.com"), f"enrollments/{self.enrollment}/graduate/"
        self.denied(self.patch(teacher, f"students/{self.lia['id']}/", {"full_name": "x"}), 403)
        self.ok(self.post(teacher, url, {"graduation": "Azul", "date": "2026-12-01", "notes": "Exame"}))
        history = self.ok(self.ana.get(f"/api/students/{self.lia['id']}/graduations/"))
        self.assertEqual([(g["name"], g["by_name"], g["notes"]) for g in history],
                         [("Azul", "prof@t.com", "Exame"), ("Branca", "ana@t.com", "")])
        self.assertEqual(self.ok(self.student.get("/api/me/"))["enrollments"][0]["graduation"], "Azul")
        self.denied(self.post(teacher, url, {"graduation": "Azul"}))
        self.denied(self.post(teacher, url, {"graduation": "Roxa", "date": "2099-01-01"}))
        for client, code in ((self.student, 403), (self.login("rec@t.com"), 403), (self.beto, 404)):
            self.denied(self.post(client, url, {"graduation": "Preta"}), code)
        # Pelo cadastro do aluno também entra no histórico; salvar sem mudar, não
        body = {"enrollments": [{"modality_id": self.modality["id"], "graduation": "Roxa"}]}
        for _ in range(2):
            self.ok(self.patch(self.ana, f"students/{self.lia['id']}/", body))
        self.assertEqual(Graduation.objects.count(), 3)
        self.ok(self.ana.delete(f"/api/enrollments/{self.enrollment}/"))
        self.denied(self.post(self.ana, url, {"graduation": "Preta"}))

    # --- pagamento online ---

    def test_connect_account(self):
        with mercado_pago() as fake:
            self.assertIn("access_token", self.post(
                self.ana, f"gateway/{self.gym}/", {"access_token": TOKEN + "x"}).json()["errors"])
            fake.down = "rede"
            self.denied(self.connect(), 503)
            self.assertFalse(GatewayAccount.objects.exists())
            fake.down = None
            data = self.ok(self.connect())
            self.assertEqual((data["connected"], data["token_hint"]), (True, "9876"))
            self.assertNotIn(TOKEN, str(self.ok(self.ana.get(f"/api/gateway/{self.gym}/"))))
            self.assertNotIn(TOKEN[8:], GatewayAccount.objects.get().access_token)
            staff = self.new_staff(self.ana, "f@t.com", ["financeiro.ver", "financeiro.editar"]) and self.login("f@t.com")
            for client, code in ((self.beto, 404), (staff, 403), (self.student, 403), (APIClient(), 401)):
                for method in ("get", "post", "delete"):
                    self.denied(getattr(client, method)(f"/api/gateway/{self.gym}/"), code)
            self.ok(self.ana.delete(f"/api/gateway/{self.gym}/"))
            self.denied(self.checkout())

    def test_pay_online(self):
        with mercado_pago() as fake:
            self.connect()
            url = self.ok(self.checkout())["url"]
            self.assertEqual(self.ok(self.checkout())["url"], url)  # reaproveita a página aberta
            self.assertEqual(len(fake.preferences), 1)
            sent = fake.preferences[0]
            self.assertEqual((sent["items"][0]["unit_price"], sent["external_reference"] in url), (180.0, True))
            self.assertTrue(sent["notification_url"].startswith("https://ana.t.com/avisos/mercadopago/"))
            self.denied(self.checkout(self.leo), 404)
            self.assertTrue(self.ok(self.student.get("/api/me/payments/"))[0]["started"])
            fake.pay(1, status="pending")
            self.ok(self.notify(fake, 1))
            self.assertEqual(self.status(), self.charge["status"])
            fake.pay(1)
            for _ in range(3):
                self.ok(self.notify(fake, 1))
            paid = self.ok(self.ana.get(f"/api/payments/{self.charge['id']}/"))
            self.assertEqual((paid["status"], paid["payment_method"], paid["paid_at"][:10]), ("paid", "pix", "2026-12-20"))
            self.assertEqual((OnlinePayment.objects.count(), self.reviews()), (1, []))
            self.denied(self.checkout())

    def test_sync_without_notice(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            url = f"me/payments/{self.charge['id']}/sync/"
            self.assertNotEqual(self.ok(self.post(self.student, url))["status"], "paid")
            fake.pay(1, payment_type_id="credit_card")
            self.denied(self.post(self.leo, url), 404)
            self.assertEqual(self.ok(self.post(self.student, url))["status"], "paid")

    def test_daily_check(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            fake.pay(1)
            call_command("conferir_pagamentos", stdout=StringIO())
            self.assertEqual(self.status(), "paid")

    def test_false_notice_changes_nothing(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            open_status = self.status()
            self.ok(self.notify(fake, 999))  # pagamento que não existe
            self.denied(self.notify(fake, 1, "f" * 32), 404)
            fake.pay(2, reference="de-outra-cobranca")
            self.ok(self.notify(fake, 2))
            fake.pay(3, status="rejected")
            self.ok(self.notify(fake, 3))
            reference = fake.preferences[0]["external_reference"]
            for body in ({}, [], {"type": "payment", "data": "x"}, {"type": "payment", "data": {"id": "../x"}}):
                self.ok(APIClient().post(f"/api/webhooks/mercadopago/{reference}/", body, format="json"))
            self.assertEqual((self.status(), self.reviews()), (open_status, []))
            fake.down = 500
            self.denied(self.notify(fake, 1), 503)  # pede nova tentativa ao Mercado Pago

    def test_doubtful_money_goes_to_review(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            open_status = self.status()
            fake.pay(1, amount=1)
            fake.pay(2, live_mode=False)
            for pk in (1, 2):
                self.ok(self.notify(fake, pk))
            self.assertEqual((self.status(), len(self.reviews())), (open_status, 2))
            self.ok(self.post(self.ana, f"payments/{self.charge['id']}/pay/", {"payment_method": "cash"}))
            fake.pay(3)
            self.ok(self.notify(fake, 3))
            row = self.reviews()[0]
            self.assertIn("duas vezes", row["reason"])
            self.assertEqual(self.ok(self.ana.get(f"/api/payments/{self.charge['id']}/"))["payment_method"], "cash")
            self.assertEqual(self.reviews(self.beto), [])
            self.denied(self.post(self.beto, f"online-payments/review/{row['id']}/"), 404)
            self.denied(self.student.get("/api/online-payments/review/"), 403)
            self.ok(self.post(self.ana, f"online-payments/review/{row['id']}/"))
            self.ok(self.notify(fake, 3))
            self.assertEqual(len(self.reviews()), 2)

    def test_changed_amount_opens_a_new_page(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            self.ok(self.patch(self.ana, f"payments/{self.charge['id']}/", {"amount": "150.00"}))
            self.ok(self.checkout())
            self.assertEqual([p["items"][0]["unit_price"] for p in fake.preferences], [180.0, 150.0])
            Checkout.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
            self.ok(self.checkout())
            self.assertEqual(len(fake.preferences), 3)
            fake.pay(1, reference=fake.preferences[0]["external_reference"])  # pagou o valor antigo
            self.ok(self.notify(fake, 1, fake.preferences[0]["external_reference"]))
            self.assertNotEqual(self.status(), "paid")
            self.assertIn("diferente", self.reviews()[0]["reason"])

    def test_test_mode_and_refund(self):
        with mercado_pago() as fake:
            self.connect(test_mode=True)
            self.ok(self.checkout())
            fake.pay(1, live_mode=False)
            self.ok(self.notify(fake, 1))
            self.assertEqual(self.status(), "paid")
            fake.pay(1, live_mode=False, status="refunded", transaction_amount_refunded=180)
            self.ok(self.notify(fake, 1))
            self.assertNotEqual(self.status(), "paid")
            self.assertIn("devolvido", self.reviews()[0]["reason"])
            self.ok(self.notify(fake, 1))
            self.assertEqual(Payment.objects.get(pk=self.charge["id"]).status, "pending")

from contextlib import contextmanager
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from financial import mercadopago as mp
from financial.application.online import notice_key
from financial.models import Checkout, GatewayAccount, OnlinePayment, Payment
from gym.models import Graduation, User

from .base import PASSWORD, ApiTest

TOKEN = "APP_USR-1234567890-abcdef-9876"
ORIGIN = {"HTTP_X_PANEL_ORIGIN": "https://ana.t.com"}


class FakeMercadoPago:
    """Responde como a API de Orders: guarda as orders criadas e o que aconteceu com elas."""

    def __init__(self):
        self.sent, self.orders, self.down, self.prefix = [], {}, None, "ORD"

    def __call__(self, token, method, path, body=None, params=None, key=None):
        if self.down:
            raise mp.GatewayError(self.down if self.down != "rede" else None)
        if token != TOKEN:
            raise mp.GatewayError(403)
        if (method, path) == ("POST", "/v1/orders"):
            if "recusado" in body["payer"]["email"]:
                raise mp.GatewayError(400, '{"errors":[{"code":"property_value","details":["payer.email"]}]}')
            assert key and body["total_amount"] == body["items"][0]["unit_price"]
            self.sent.append(body)
            order_id = f"{self.prefix}{len(self.sent):026d}"
            self.orders[order_id] = {
                "id": order_id, "status": "created", "status_detail": "created", "currency": "BRL",
                "external_reference": body["external_reference"], "total_amount": body["total_amount"],
                "checkout_url": f"https://mp.test/{order_id}",
            }
            return self.orders[order_id]
        if path == "/v1/orders":
            assert {"begin_date", "end_date"} <= set(params)
            return {"data": []}
        found = self.orders.get(path.split("/")[-1])
        if not found:
            raise mp.GatewayError(404)
        return found

    def order_id(self, number=None):
        return list(self.orders)[(number or len(self.orders)) - 1]

    def pay(self, number=None, amount="180.00", kind=("pix", "bank_transfer"), status="processed", refund=None, **extra):
        self.orders[self.order_id(number)].update({
            "status": status, "total_paid_amount": amount, "last_updated_date": "2026-12-20T14:00:00.045317772Z",
            "transactions": {
                "payments": [{"id": "PAY1", "status": status, "payment_method": {"id": kind[0], "type": kind[1]}}],
                "refunds": [{"id": "REF1", "status": "processed", "amount": refund}] if refund else [],
            }, **extra,
        })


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

    def checkout(self, client=None, email="lia@t.com"):
        return (client or self.student).post(
            f"/api/me/payments/{self.charge['id']}/checkout/", {"email": email}, format="json", **ORIGIN)

    def notify(self, order_id, gym_id=None, key=None):
        key = key or notice_key(gym_id or self.gym)
        return self.post(APIClient(), f"webhooks/mercadopago/{key}/", {"type": "order", "data": {"id": order_id}})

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

    def test_notice_address(self):
        path = self.ok(self.ana.get(f"/api/gateway/{self.gym}/"))["notice_path"]
        self.assertRegex(path, r"^/avisos/mercadopago/[0-9a-f]{32}$")
        with mercado_pago():
            self.assertEqual(self.ok(self.connect())["notice_path"], path)
        self.assertNotEqual(self.ok(self.ana.get(f"/api/gateway/{self.gym2}/"))["notice_path"], path)

    def test_pay_online(self):
        with mercado_pago() as fake:
            self.connect()
            url = self.ok(self.checkout())["url"]
            self.assertEqual(self.ok(self.checkout())["url"], url)  # reaproveita a página aberta
            self.assertEqual(len(fake.sent), 1)
            sent = fake.sent[0]
            self.assertEqual((sent["total_amount"], sent["processing_mode"], sent["payer"]),
                             ("180.00", "manual", {"email": "lia@t.com", "first_name": "Lia"}))
            self.assertEqual(sent["config"]["online"]["success_url"],
                             f"https://ana.t.com/aluno/pagamentos?cobranca={self.charge['id']}")
            self.denied(self.checkout(self.leo), 404)
            self.assertTrue(self.ok(self.student.get("/api/me/payments/"))[0]["started"])
            order = fake.order_id()
            for status in ("created", "processing", "action_required", "failed", "expired", "canceled"):
                fake.pay(status=status)
                self.ok(self.notify(order))
                self.assertEqual(self.status(), self.charge["status"])
            self.assertFalse(OnlinePayment.objects.exists())
            fake.pay()
            for _ in range(3):
                self.ok(self.notify(order))
            paid = self.ok(self.ana.get(f"/api/payments/{self.charge['id']}/"))
            self.assertEqual((paid["status"], paid["payment_method"], paid["paid_at"][:10]), ("paid", "pix", "2026-12-20"))
            self.assertEqual((OnlinePayment.objects.count(), self.reviews()), (1, []))
            self.denied(self.checkout())

    def test_gyms_sharing_an_account(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.post(self.ana, f"gateway/{self.gym2}/", {"access_token": TOKEN}))
            self.ok(self.checkout())
            fake.pay()
            self.ok(self.notify(fake.order_id(), gym_id=self.gym2))
            self.assertEqual(self.status(), "paid")

    def test_payer_email(self):
        with mercado_pago() as fake:
            self.connect()
            for email in ("", "invalido", "recusado@t.com"):
                self.assertIn("email", self.checkout(email=email).json()["errors"])
            self.assertFalse(Checkout.objects.exists())
            self.ok(self.checkout(email="mae@t.com"))
            self.assertIsNone(User.objects.get(pk=self.lia["id"]).email)  # não vira login
            leo = self.ok(self.post(self.ana, "payments/", {
                "gym_id": self.gym, "user_id": self.other["id"], "amount": "50", "due_date": "2027-01-20"}))
            self.ok(self.leo.post(f"/api/me/payments/{leo['id']}/checkout/"))  # usa o do cadastro
            self.assertEqual([s["payer"]["email"] for s in fake.sent], ["mae@t.com", "leo@t.com"])
            self.assertNotIn("config", fake.sent[1])  # sem HTTPS

    def test_sync_without_notice(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            url = f"me/payments/{self.charge['id']}/sync/"
            self.assertNotEqual(self.ok(self.post(self.student, url))["status"], "paid")
            fake.pay(kind=("visa", "credit_card"), amount="197.40")  # parcelado com juros
            self.denied(self.post(self.leo, url), 404)
            self.assertEqual(self.ok(self.post(self.student, url))["status"], "paid")
            self.assertEqual(self.ok(self.ana.get(f"/api/payments/{self.charge['id']}/"))["payment_method"], "card")

    def test_daily_check(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            fake.pay()
            Checkout.objects.update(created_at=timezone.now() - timedelta(hours=30))
            call_command("conferir_pagamentos", horas=26, stdout=StringIO())
            self.assertNotEqual(self.status(), "paid")
            call_command("conferir_pagamentos", stdout=StringIO())
            self.assertEqual(self.status(), "paid")

    def test_false_notice_changes_nothing(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            open_status, order = self.status(), fake.order_id()
            self.ok(self.notify("ORD999"))  # order que não é daqui
            self.denied(self.notify(order, key="f" * 32), 404)
            self.denied(self.notify(order, gym_id=self.gym_beto), 404)  # academia sem conta
            self.ok(self.notify(order))  # diz que pagou, mas não pagou
            fake.pay(external_reference="de-outra-cobranca")
            self.ok(self.notify(order))
            for body in ({}, [], {"type": "order", "data": "x"}, {"type": "order", "data": {"id": "../x"}}):
                self.ok(APIClient().post(f"/api/webhooks/mercadopago/{notice_key(self.gym)}/", body, format="json"))
            self.assertEqual((self.status(), self.reviews()), (open_status, []))
            fake.down = 500
            self.denied(self.notify(order), 503)  # pede nova tentativa ao Mercado Pago

    def test_doubtful_money_goes_to_review(self):
        for extra in ({"amount": "1.00"}, {"total_amount": "1.00"}, {"currency": "USD"}, {"refund": "10.00"}):
            with self.subTest(extra), mercado_pago() as fake:
                Checkout.objects.all().delete()
                self.connect()
                self.ok(self.checkout())
                fake.pay(**extra)
                self.ok(self.notify(fake.order_id()))
                self.assertEqual((self.status(), len(self.reviews())), (self.charge["status"], 1))

    def test_paid_twice(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            self.ok(self.post(self.ana, f"payments/{self.charge['id']}/pay/", {"payment_method": "cash"}))
            fake.pay()
            self.ok(self.notify(fake.order_id()))
            row = self.reviews()[0]
            self.assertIn("duas vezes", row["reason"])
            self.assertEqual(self.ok(self.ana.get(f"/api/payments/{self.charge['id']}/"))["payment_method"], "cash")
            self.assertEqual(self.reviews(self.beto), [])
            self.denied(self.post(self.beto, f"online-payments/review/{row['id']}/"), 404)
            self.denied(self.student.get("/api/online-payments/review/"), 403)
            self.ok(self.post(self.ana, f"online-payments/review/{row['id']}/"))
            self.ok(self.notify(fake.order_id()))
            self.assertEqual(self.reviews(), [])

    def test_changed_amount_opens_a_new_page(self):
        with mercado_pago() as fake:
            self.connect()
            self.ok(self.checkout())
            self.ok(self.patch(self.ana, f"payments/{self.charge['id']}/", {"amount": "150.00"}))
            self.ok(self.checkout())
            self.assertEqual([o["total_amount"] for o in fake.sent], ["180.00", "150.00"])
            Checkout.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
            self.ok(self.checkout())
            self.assertEqual(len(fake.sent), 3)
            Checkout.objects.filter(order_id=fake.order_id(3)).update(order_id="")  # aberta pela API antiga
            self.ok(self.checkout())
            self.ok(self.post(self.student, f"me/payments/{self.charge['id']}/sync/"))
            self.assertEqual(len(fake.sent), 4)
            fake.pay(1)  # pagou o valor antigo
            self.ok(self.notify(fake.order_id(1)))
            self.assertNotEqual(self.status(), "paid")
            self.assertIn("diferente", self.reviews()[0]["reason"])

    def test_test_mode_and_refund(self):
        with mercado_pago() as fake:
            fake.prefix = "ORDTST"
            self.connect()
            self.ok(self.checkout())
            fake.pay()
            self.ok(self.notify(fake.order_id()))
            self.assertIn("teste", self.reviews()[0]["reason"])
            Checkout.objects.all().delete()
            self.connect(test_mode=True)
            self.ok(self.checkout())
            self.assertTrue(fake.sent[-1]["payer"]["email"].endswith("@testuser.com"))
            order = fake.order_id()
            fake.pay()
            self.ok(self.notify(order))
            self.assertEqual(self.status(), "paid")
            fake.pay(refund="30.00")
            self.ok(self.notify(order))
            self.assertEqual((self.status(), len(self.reviews())), ("paid", 1))
            self.ok(self.post(self.ana, f"online-payments/review/{self.reviews()[0]['id']}/"))
            fake.pay(status="refunded", refund="180.00")
            for _ in range(2):
                self.ok(self.notify(order))
            self.assertIn("devolvido", self.reviews()[0]["reason"])
            self.assertEqual(Payment.objects.get(pk=self.charge["id"]).status, "pending")

import io
import tempfile
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth.hashers import make_password
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from company.models import Company
from financial.models import Checkout, GatewayAccount, OnlinePayment
from gym.models import User
from products.models import Category
from tenants.models import Tenant

from .base import PASSWORD, ApiTest


class TenantTest(ApiTest):
    def setUp(self):
        super().setUp()
        User.objects.create(
            email="dono@t.com", full_name="Dono", level="platform", password=make_password(PASSWORD)
        )
        self.central = self.login("dono@t.com")

    def new_tenant(self, domain="dojo.com", **extra):
        return self.post(self.central, "tenants/", {
            "name": "Dojo Sul", "domain": domain, "accent": "#1f7a4d", "monthly_fee": "199.90", "due_day": 10,
            "admin": {"full_name": "Caio", "email": "caio@dojo.com", "password": PASSWORD}, **extra,
        })

    def enter(self, email, tenant=None, password=PASSWORD):
        headers = {"HTTP_X_TENANT": tenant} if tenant else {}
        return APIClient().post(
            "/api/auth/login/", {"login": email, "password": password}, format="json", **headers
        )

    def remove(self, client, tenant, confirm=None):
        return client.delete(f"/api/tenants/{tenant.pk}/", {"confirm": confirm or tenant.domain}, format="json")

    def test_create_and_use(self):
        tenant = self.ok(self.new_tenant(), 201)
        self.assertEqual((tenant["accent"], tenant["admins"][0]["email"]), ("#1F7A4D", "caio@dojo.com"))
        self.assertNotIn("password", tenant["admins"][0])
        caio = self.login("caio@dojo.com")
        self.assertEqual(caio.session_data["tenant"]["name"], "Dojo Sul")
        self.assertEqual(caio.session_data["gyms"], [])
        gym = self.new_gym(caio, "Sul", "11.222.333/0001-81")  # mesmo CNPJ em outro cliente
        self.new_student(caio, gym)
        listed = {t["domain"]: t for t in self.ok(self.central.get("/api/tenants/"))}
        self.assertEqual((listed["dojo.com"]["gyms"], listed["dojo.com"]["students"]), (1, 1))
        self.assertEqual((listed["ana.t.com"]["gyms"], listed["ana.t.com"]["students"]), (2, 0))

    @override_settings(CENTRAL_DOMAIN="painel.central.com")
    def test_invalid(self):
        for domain in ("", "ana.t.com", "https://WWW.ana.t.com/login", "dojo", "dojo sul.com", "-x.com", "a..com",
                       "painel.central.com"):
            self.assertIn("domain", self.new_tenant(domain).json()["errors"], domain)
        self.assertIn("accent", self.new_tenant(accent="red;}").json()["errors"])
        self.assertIn("admin", self.new_tenant(admin=None).json()["errors"])
        weak = {"full_name": "C", "email": "c@t.com", "password": "123"}
        self.assertIn("password", self.new_tenant(admin=weak).json()["errors"]["admin"])
        taken = {**weak, "email": "ana@t.com", "password": PASSWORD}
        self.assertIn("email", self.new_tenant(admin=taken).json()["errors"]["admin"])
        self.assertFalse(Tenant.objects.filter(domain="dojo.com").exists())

    def test_only_platform_manages(self):
        ana = Tenant.objects.get(domain="ana.t.com")
        self.new_staff(self.ana, "rui@t.com", ["alunos.ver"])
        for client, code in ((self.ana, 403), (self.login("rui@t.com"), 403), (APIClient(), 401)):
            self.denied(client.get("/api/tenants/"), code)
            self.denied(self.patch(client, f"tenants/{ana.pk}/", {"name": "x"}), code)
            self.denied(self.post(client, f"tenants/{ana.pk}/admins/", {}), code)
            self.denied(self.remove(client, ana), code)

    def test_platform_sees_no_tenant_data(self):
        # Registros soltos, sem cliente, também não podem aparecer
        Category.objects.create(name="Solta")
        Company.objects.create(name="Solta", email="s@t.com")
        for url in ("companies", "students", "staff", "roles", "categories", "products", "sales",
                    "payments", "entries", "dashboard", "reports/financeiro", "users"):
            self.denied(self.central.get(f"/api/{url}/"), 403) if url != "dashboard" else self.assertEqual(
                self.ok(self.central.get("/api/dashboard/"))["companies"], 0)
        self.denied(self.post(self.central, "companies/", {}), 403)

    def test_address_limits_login_and_session(self):
        self.ok(self.enter("ana@t.com", "ana.t.com"))
        for email, tenant in (("ana@t.com", "beto.t.com"), ("ana@t.com", "central"), ("dono@t.com", "ana.t.com"),
                              ("ana@t.com", "nada")):
            wrong = self.enter(email, tenant)
            self.assertEqual(self.denied(wrong, 401), self.denied(self.enter(email, "ana.t.com", "x"), 401))
        self.ok(self.enter("dono@t.com", "central"))
        self.ok(self.ana.get("/api/auth/me/", HTTP_X_TENANT="ana.t.com"))
        self.denied(self.ana.get("/api/auth/me/", HTTP_X_TENANT="beto.t.com"), 401)
        refresh = {"refresh": self.ana.session_data["refresh"]}
        send = lambda t: APIClient().post("/api/auth/refresh/", refresh, format="json", HTTP_X_TENANT=t)
        self.denied(send("beto.t.com"), 401)
        self.ok(send("ana.t.com"))

    def test_suspend_blocks_at_once(self):
        ana = Tenant.objects.get(domain="ana.t.com")
        self.ok(self.patch(self.central, f"tenants/{ana.pk}/", {"status": "suspended"}))
        self.denied(self.ana.get("/api/companies/"), 401)
        self.assertIn("suspenso", self.denied(self.enter("ana@t.com", "ana.t.com"), 403))
        self.denied(APIClient().post(
            "/api/auth/refresh/", {"refresh": self.ana.session_data["refresh"]}, format="json"), 401)
        self.ok(self.beto.get("/api/companies/"))
        self.ok(self.patch(self.central, f"tenants/{ana.pk}/", {"status": "active"}))
        self.assertEqual(len(self.ok(self.ana.get("/api/companies/"))), 2)

    def test_admins_share_the_tenant(self):
        ana = Tenant.objects.get(domain="ana.t.com")
        url = f"tenants/{ana.pk}/admins/"
        bia = self.ok(self.post(self.central, url, {
            "full_name": "Bia", "email": "bia@t.com", "password": PASSWORD}), 201)
        client = self.login("bia@t.com")
        self.assertEqual(len(self.ok(client.get("/api/companies/"))), 2)
        self.ok(self.patch(self.central, f"{url}{bia['id']}/", {"password": PASSWORD + "x"}))
        self.denied(client.get("/api/companies/"), 401)
        first = User.objects.get(email="ana@t.com").pk
        self.ok(self.patch(self.central, f"{url}{first}/", {"status": "inactive"}))
        self.assertIn("status", self.patch(
            self.central, f"{url}{bia['id']}/", {"status": "inactive"}).json()["errors"])
        beto = Tenant.objects.get(domain="beto.t.com")
        self.denied(self.patch(self.central, f"tenants/{beto.pk}/admins/{first}/", {"full_name": "x"}), 404)

    def test_username_login(self):
        admin = {"full_name": "Caio", "username": "Admin", "password": PASSWORD}
        for domain in ("https://www.Dojo.com/", "arena.com"):  # o mesmo usuário em dois clientes
            made = self.ok(self.new_tenant(domain, admin=admin), 201)
            self.assertEqual((made["admins"][0]["username"], made["admins"][0]["email"]), ("admin", None))
        dojo = Tenant.objects.get(domain="dojo.com")
        session = self.ok(self.enter(" ADMIN ", "dojo.com"))
        self.assertEqual((session["tenant"]["domain"], session["login"]), ("dojo.com", "admin"))
        self.assertEqual(self.ok(self.enter("admin", "arena.com"))["tenant"]["domain"], "arena.com")
        for address in (None, "ana.t.com", "central", "nada.com"):
            self.denied(self.enter("admin", address), 401)
        url = f"tenants/{dojo.pk}/admins/"
        self.assertIn("username", self.post(self.central, url, admin).json()["errors"])
        self.assertIn("username", self.post(self.central, url, {**admin, "username": "a@b"}).json()["errors"])
        self.assertIn("username", self.post(self.central, url, {**admin, "username": ""}).json()["errors"])
        mine = User.objects.get(username="admin", tenant_id=dojo.pk)
        self.assertIn("username", self.patch(
            self.central, f"{url}{mine.pk}/", {"username": None}).json()["errors"])
        self.ok(self.patch(self.central, f"{url}{mine.pk}/", {"username": "", "email": "caio@dojo.com"}))
        self.ok(self.enter("caio@dojo.com", "dojo.com"))

    def test_billing(self):
        ana = Tenant.objects.get(domain="ana.t.com")
        saved = self.ok(self.patch(self.central, f"tenants/{ana.pk}/", {
            "payment_method": "boleto", "paid_until": "2027-01-10", "document": "11.222.333/0001-81"}))
        self.assertEqual((saved["payment_method"], saved["paid_until"]), ("boleto", "2027-01-10"))
        self.ok(self.patch(self.central, f"tenants/{ana.pk}/", {"payment_method": None, "paid_until": None}))
        self.assertIn("payment_method", self.patch(
            self.central, f"tenants/{ana.pk}/", {"payment_method": "x"}).json()["errors"])

    def test_delete_erases_only_this_tenant(self):
        def fill(client, gym, image):
            url = f"http://x/media/{image}"
            group = {"name": "Noite", "weekdays": ["seg"], "start_time": "19:00", "end_time": "20:00"}
            modality = self.new_modality(client, gym, class_groups=[group])
            student = self.new_student(client, gym, avatar_url=url, modality_ids=[modality["id"]])
            enrollment = student["enrollments"][0]["id"]
            self.ok(self.post(client, f"enrollments/{enrollment}/graduate/", {"graduation": "Azul"}))
            category = self.ok(self.post(client, "categories/", {"name": "Bebidas"}))
            product = self.new_product(client, gym, category=category["id"], image_url=url)
            self.ok(self.post(client, "roles/", {"name": "Recepção", "permissions": ["alunos.ver"]}))
            self.new_staff(client, f"staff{gym}@t.com", ["alunos.ver"], gym)
            self.ok(self.post(client, "sales/", {
                "gym_id": gym, "customer_id": student["id"], "status": "open",
                "items": [{"product_id": product["id"], "quantity": 1}]}))
            payment = self.ok(self.post(client, "payments/", {
                "gym_id": gym, "user_id": student["id"], "amount": "10.00", "due_date": "2027-01-01"}))
            GatewayAccount.objects.create(gym_id=gym, access_token="x", token_hint="x")
            checkout = Checkout.objects.create(
                gym_id=gym, payment_id=payment["id"], reference=f"r{gym}", amount=10, url="https://x",
                expires_at=timezone.now())
            OnlinePayment.objects.create(gym_id=gym, checkout=checkout, provider_id="1", status="approved", amount=10)
            self.ok(self.post(client, "entries/", {
                "gym_id": gym, "type": "despesa", "description": "Luz", "amount": "5.00", "due_date": "2027-01-01"}))

        models = [m for m in apps.get_models() if m._meta.app_label in (
            "tenants", "company", "gym", "administrative", "modalities", "products", "financial")]
        count = lambda: {m.__name__: m.objects.count() for m in models}
        with tempfile.TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            names = [default_storage.save(f"imagens/{c * 32}.webp", ContentFile(b"x")) for c in "abc"]
            fill(self.beto, self.gym_beto, names[0])
            before = count()
            self.assertEqual([m for m, n in before.items() if not n], [])  # todas as tabelas têm dados
            self.ok(self.new_tenant(logo=f"http://x/media/{names[2]}"), 201)
            caio = self.login("caio@dojo.com")
            fill(caio, self.new_gym(caio, "Sul", "11.222.333/0001-81"), names[1])
            # O endereço da imagem é livre: apontar para a de outro cliente não pode apagá-la
            self.new_student(caio, caio.get("/api/companies/").json()["data"][0]["id"],
                             avatar_url=f"http://x/media/{names[0]}")
            dojo = Tenant.objects.get(domain="dojo.com")
            self.denied(self.remove(self.central, dojo, "outro.com"))
            self.ok(caio.get("/api/companies/"))
            with self.captureOnCommitCallbacks(execute=True):
                self.ok(self.remove(self.central, dojo), 200)
            self.assertEqual(count(), before)
            self.assertEqual([default_storage.exists(n) for n in names], [True, False, False])
        self.denied(caio.get("/api/companies/"), 401)
        self.denied(self.enter("caio@dojo.com"), 401)
        self.ok(self.new_tenant(), 201)  # domínio e e-mail ficam livres

    def test_tenant_id_cannot_be_sent(self):
        mine, other = Tenant.objects.get(domain="ana.t.com").pk, Tenant.objects.get(domain="beto.t.com").pk
        student = self.new_student(tenant_id=other)
        self.assertNotIn("tenant_id", student)
        self.ok(self.patch(self.ana, f"students/{student['id']}/", {"tenant_id": other}))
        self.assertEqual(User.objects.get(pk=student["id"]).tenant_id, mine)
        staff = self.new_staff(self.ana, "rui@t.com", ["alunos.ver"], tenant_id=other)
        self.assertEqual(User.objects.get(pk=staff["user_id"]).tenant_id, mine)
        self.ok(self.patch(self.ana, f"companies/{self.gym}/", {"tenant_id": other}))
        self.assertEqual(Company.objects.get(pk=self.gym).tenant_id, mine)

    def test_brand(self):
        get = lambda **h: APIClient().get("/api/brand/", **h)
        self.assertIsNone(self.ok(get()))
        self.assertIsNone(self.ok(get(HTTP_X_TENANT="central")))
        self.denied(get(HTTP_X_TENANT="nada"), 404)
        self.assertEqual(
            set(self.ok(get(HTTP_X_TENANT="ana.t.com"))), {"name", "domain", "logo", "accent", "status"})

    def test_command(self):
        run = lambda *a: call_command("criar_admin", *a, stdout=io.StringIO())
        loose = Company.objects.create(name="Solta", email="s@t.com")
        with patch("gym.management.commands.criar_admin.getpass", return_value=PASSWORD):
            run("--email", "c@t.com", "--nome", "C", "--central")
            run("--email", "d@t.com", "--nome", "D", "--cliente", "ana.t.com", "--assumir-academias")
        self.ok(self.enter("c@t.com", "central"))
        self.ok(self.enter("d@t.com", "ana.t.com"))
        loose.refresh_from_db()
        self.assertEqual(loose.tenant_id, Tenant.objects.get(domain="ana.t.com").pk)
        for args in (["--cliente", "nada"], ["--cliente", "beto.t.com"], ["--central"]):
            with self.assertRaises(CommandError):
                run("--email", "ana@t.com", *args)

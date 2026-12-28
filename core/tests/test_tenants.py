import io
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from company.models import Company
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

    def new_tenant(self, slug="dojo", **extra):
        return self.post(self.central, "tenants/", {
            "name": "Dojo Sul", "slug": slug, "accent": "#1f7a4d", "monthly_fee": "199.90", "due_day": 10,
            "admin": {"full_name": "Caio", "email": f"caio@{slug}.com", "password": PASSWORD}, **extra,
        })

    def enter(self, email, tenant=None, password=PASSWORD):
        headers = {"HTTP_X_TENANT": tenant} if tenant else {}
        return APIClient().post(
            "/api/auth/login/", {"email": email, "password": password}, format="json", **headers
        )

    def test_create_and_use(self):
        tenant = self.ok(self.new_tenant(), 201)
        self.assertEqual((tenant["accent"], tenant["admins"][0]["email"]), ("#1F7A4D", "caio@dojo.com"))
        self.assertNotIn("password", tenant["admins"][0])
        caio = self.login("caio@dojo.com")
        self.assertEqual(caio.session_data["tenant"]["name"], "Dojo Sul")
        self.assertEqual(caio.session_data["gyms"], [])
        gym = self.new_gym(caio, "Sul", "11.222.333/0001-81")  # mesmo CNPJ em outro cliente
        self.new_student(caio, gym)
        listed = {t["slug"]: t for t in self.ok(self.central.get("/api/tenants/"))}
        self.assertEqual((listed["dojo"]["gyms"], listed["dojo"]["students"]), (1, 1))
        self.assertEqual((listed["ana"]["gyms"], listed["ana"]["students"]), (2, 0))

    def test_invalid(self):
        for slug in ("central", "ana", "Dojo Sul", "a", "-x", "x-", "á1"):
            self.assertIn("slug", self.new_tenant(slug).json()["errors"], slug)
        self.assertIn("accent", self.new_tenant(accent="red;}").json()["errors"])
        self.assertIn("admin", self.new_tenant(admin=None).json()["errors"])
        weak = {"full_name": "C", "email": "c@t.com", "password": "123"}
        self.assertIn("password", self.new_tenant(admin=weak).json()["errors"]["admin"])
        taken = {**weak, "email": "ana@t.com", "password": PASSWORD}
        self.assertIn("email", self.new_tenant(admin=taken).json()["errors"]["admin"])
        self.assertFalse(Tenant.objects.filter(slug="dojo").exists())

    def test_only_platform_manages(self):
        ana = Tenant.objects.get(slug="ana")
        self.new_staff(self.ana, "rui@t.com", ["alunos.ver"])
        for client, code in ((self.ana, 403), (self.login("rui@t.com"), 403), (APIClient(), 401)):
            self.denied(client.get("/api/tenants/"), code)
            self.denied(self.patch(client, f"tenants/{ana.pk}/", {"name": "x"}), code)
            self.denied(self.post(client, f"tenants/{ana.pk}/admins/", {}), code)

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
        self.ok(self.enter("ana@t.com", "ana"))
        for email, tenant in (("ana@t.com", "beto"), ("ana@t.com", "central"), ("dono@t.com", "ana"),
                              ("ana@t.com", "nada")):
            wrong = self.enter(email, tenant)
            self.assertEqual(self.denied(wrong, 401), self.denied(self.enter(email, "ana", "x"), 401))
        self.ok(self.enter("dono@t.com", "central"))
        self.ok(self.ana.get("/api/auth/me/", HTTP_X_TENANT="ana"))
        self.denied(self.ana.get("/api/auth/me/", HTTP_X_TENANT="beto"), 401)
        refresh = {"refresh": self.ana.session_data["refresh"]}
        send = lambda t: APIClient().post("/api/auth/refresh/", refresh, format="json", HTTP_X_TENANT=t)
        self.denied(send("beto"), 401)
        self.ok(send("ana"))

    def test_suspend_blocks_at_once(self):
        ana = Tenant.objects.get(slug="ana")
        self.ok(self.patch(self.central, f"tenants/{ana.pk}/", {"status": "suspended"}))
        self.denied(self.ana.get("/api/companies/"), 401)
        self.assertIn("suspenso", self.denied(self.enter("ana@t.com", "ana"), 403))
        self.denied(APIClient().post(
            "/api/auth/refresh/", {"refresh": self.ana.session_data["refresh"]}, format="json"), 401)
        self.ok(self.beto.get("/api/companies/"))
        self.ok(self.patch(self.central, f"tenants/{ana.pk}/", {"status": "active"}))
        self.assertEqual(len(self.ok(self.ana.get("/api/companies/"))), 2)
        self.denied(self.central.delete(f"/api/tenants/{ana.pk}/"), 405)

    def test_admins_share_the_tenant(self):
        ana = Tenant.objects.get(slug="ana")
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
        beto = Tenant.objects.get(slug="beto")
        self.denied(self.patch(self.central, f"tenants/{beto.pk}/admins/{first}/", {"full_name": "x"}), 404)

    def test_tenant_id_cannot_be_sent(self):
        mine, other = Tenant.objects.get(slug="ana").pk, Tenant.objects.get(slug="beto").pk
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
            set(self.ok(get(HTTP_X_TENANT="ana"))), {"name", "slug", "logo", "accent", "status"})

    def test_command(self):
        run = lambda *a: call_command("criar_admin", *a, stdout=io.StringIO())
        loose = Company.objects.create(name="Solta", email="s@t.com")
        with patch("gym.management.commands.criar_admin.getpass", return_value=PASSWORD):
            run("--email", "c@t.com", "--nome", "C", "--central")
            run("--email", "d@t.com", "--nome", "D", "--cliente", "ana", "--assumir-academias")
        self.ok(self.enter("c@t.com", "central"))
        self.ok(self.enter("d@t.com", "ana"))
        loose.refresh_from_db()
        self.assertEqual(loose.tenant_id, Tenant.objects.get(slug="ana").pk)
        for args in (["--cliente", "nada"], ["--cliente", "beto"], ["--central"]):
            with self.assertRaises(CommandError):
                run("--email", "ana@t.com", *args)

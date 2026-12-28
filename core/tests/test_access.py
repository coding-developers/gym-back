from io import StringIO

from rest_framework.test import APIClient

from core.access import ALL_PERMISSIONS
from gym.models import User

from .base import PASSWORD, ApiTest

PRIVATE = [
    "users", "students", "enrollments", "staff", "roles", "companies", "modalities", "products",
    "categories", "sales", "payments", "product-transactions", "entries", "payments/summary",
    "online-payments/review", "payments/transactions", "dashboard", "permissions", "auth/me", "reports/financeiro",
]


class PublicAccessTest(ApiTest):
    def test_nothing_is_open_without_login(self):
        anonymous = APIClient()
        for url in PRIVATE:
            with self.subTest(url):
                self.assertEqual(anonymous.get(f"/api/{url}/").status_code, 401)
        for url in ("users", "students", "staff", "companies", "uploads"):
            with self.subTest(url):
                self.assertEqual(anonymous.post(f"/api/{url}/", {}).status_code, 401)

    def test_student_login_reaches_no_management_route(self):
        self.new_student(email="aluno@t.com", password=PASSWORD)
        student = self.login("aluno@t.com")
        for url in PRIVATE:
            if url in ("dashboard", "permissions", "auth/me"):
                continue
            with self.subTest(url):
                self.assertEqual(student.get(f"/api/{url}/").status_code, 403)
        self.denied(self.post(student, "companies/", {}), 403)
        self.assertEqual(self.ok(student.get("/api/dashboard/"))["companies"], 0)


class TenantIsolationTest(ApiTest):
    def test_other_admin_sees_and_changes_nothing(self):
        modality = self.new_modality()
        product = self.new_product()
        student = self.new_student(modality_ids=[modality["id"]])
        staff = self.new_staff(self.ana, "f@t.com", ["alunos.ver"])
        category = self.ok(self.post(self.ana, "categories/", {"name": "Bebidas"}))
        role = self.ok(self.post(self.ana, "roles/", {"name": "Recepção", "permissions": []}))
        self.ok(self.post(self.ana, "payments/generate/"))
        sale = self.ok(self.post(self.ana, "sales/", {
            "gym_id": self.gym, "payment_method": "pix",
            "items": [{"product_id": product["id"], "quantity": 1}],
        }))
        entry = self.ok(self.post(self.ana, "entries/", {
            "gym_id": self.gym, "type": "despesa", "description": "Luz", "amount": "10"}))
        payment = self.ok(self.ana.get("/api/payments/"))[0]
        rows = {
            "companies": self.gym, "modalities": modality["id"], "products": product["id"],
            "students": student["id"], "users": student["id"], "staff": staff["id"],
            "categories": category["id"], "roles": role["id"], "payments": payment["id"],
            "sales": sale["id"], "entries": entry["id"],
            "enrollments": student["enrollments"][0]["id"],
        }
        for url, pk in rows.items():
            with self.subTest(url):
                self.assertNotIn(pk, [r["id"] for r in self.ok(self.beto.get(f"/api/{url}/"))]
                                 if url != "companies" else [])
                self.denied(self.beto.get(f"/api/{url}/{pk}/"), 404)
                self.denied(self.beto.delete(f"/api/{url}/{pk}/"), 404)
                if url != "sales":
                    self.denied(self.patch(self.beto, f"{url}/{pk}/", {}), 404)
        self.denied(self.post(self.beto, f"payments/{payment['id']}/pay/", {"payment_method": "pix"}), 404)
        self.assertEqual(self.ok(self.beto.get("/api/product-transactions/")), [])
        self.assertEqual(self.ok(self.beto.get(f"/api/students/?gym_id={self.gym}")), [])
        self.assertEqual(self.ok(self.beto.get("/api/payments/summary/"))["income"]["total"], 0)
        for name in ("financeiro", "inadimplencia", "vendas", "estoque", "alunos"):
            self.assertNotIn("Água", self.beto.get(f"/api/reports/{name}/").content.decode())

    def test_cannot_write_into_or_reference_another_tenant(self):
        modality, product = self.new_modality(), self.new_product()
        student = self.new_student()
        category = self.ok(self.post(self.ana, "categories/", {"name": "Bebidas"}))
        mine = {"gym_id": self.gym_beto}
        attempts = [
            ("students/", {"gym_id": self.gym, "full_name": "x"}),
            ("students/", {**mine, "full_name": "x", "modality_ids": [modality["id"]]}),
            ("products/", {**mine, "name": "x", "price": "1", "category": category["id"]}),
            ("payments/", {**mine, "user_id": student["id"], "amount": "1"}),
            ("sales/", {**mine, "payment_method": "pix", "items": [{"product_id": product["id"], "quantity": 1}]}),
            ("sales/", {**mine, "payment_method": "pix", "customer_id": student["id"], "items": []}),
            ("product-transactions/", {**mine, "product_id": product["id"], "type": "saida", "quantity": 1}),
            ("enrollments/", {"user": student["id"], "modality_id": modality["id"]}),
            ("entries/", {"gym_id": self.gym, "type": "despesa", "description": "x", "amount": "1"}),
            ("payments/generate/", {"gym_id": self.gym}),
        ]
        for url, body in attempts:
            with self.subTest(url, body=body):
                self.denied(self.post(self.beto, url, body))


class StaffPermissionTest(ApiTest):
    def test_employee_does_only_what_was_granted(self):
        self.new_staff(self.ana, "rec@t.com", ["alunos.ver", "alunos.criar"])
        staff = self.login("rec@t.com")
        self.assertEqual(staff.session_data["permissions"], ["alunos.criar", "alunos.ver"])
        self.assertEqual([g["id"] for g in staff.session_data["gyms"]], [self.gym])
        student = self.new_student(staff)
        self.denied(self.patch(staff, f"students/{student['id']}/", {"full_name": "y"}), 403)
        self.denied(staff.delete(f"/api/students/{student['id']}/"), 403)
        for url in ("staff", "products", "payments", "sales", "reports/financeiro", "companies"):
            self.denied(staff.get(f"/api/{url}/"), 403)
        # Outra academia do mesmo admin também fica fora do alcance
        self.denied(self.post(staff, "students/", {"gym_id": self.gym2, "full_name": "x"}))
        self.new_student(gym=self.gym2)
        self.assertEqual(len(self.ok(staff.get("/api/students/"))), 1)

    def test_every_permission_opens_and_closes_its_area(self):
        areas = {
            "alunos": "students", "funcionarios": "staff", "modalidades": "modalities",
            "produtos": "products", "estoque": "product-transactions", "vendas": "sales",
            "financeiro": "payments", "relatorios": "reports/alunos", "academias": "companies",
        }
        row = self.new_staff(self.ana, "f@t.com", [])
        staff = self.login("f@t.com")
        for area, url in areas.items():
            with self.subTest(area):
                self.denied(staff.get(f"/api/{url}/"), 403)
                self.ok(self.patch(self.ana, f"staff/{row['id']}/", {"permissions": [f"{area}.ver"]}))
                self.ok(staff.get(f"/api/{url}/"))

    def test_employee_cannot_escalate(self):
        manager = self.new_staff(self.ana, "ger@t.com", [
            "funcionarios.ver", "funcionarios.criar", "funcionarios.editar", "alunos.editar", "alunos.ver"])
        boss = self.new_staff(self.ana, "boss@t.com", ALL_PERMISSIONS)
        client = self.login("ger@t.com")
        new = {"gym_id": self.gym, "full_name": "x", "email": "x@t.com", "password": PASSWORD}
        self.denied(self.post(client, "staff/", {**new, "permissions": ["financeiro.ver"]}))
        self.denied(self.patch(client, f"staff/{manager['id']}/", {"salary": "9999"}), 403)
        self.denied(self.patch(client, f"staff/{boss['id']}/", {"password": "Outra#Senha99"}), 403)
        self.ok(self.post(client, "staff/", {**new, "permissions": ["alunos.ver"]}))
        role = self.ok(self.post(self.ana, "roles/", {"name": "Chefe", "permissions": ["vendas.ver"]}))
        self.denied(self.post(client, "staff/", {**new, "email": "y@t.com", "role": role["id"]}))
        # Pela rota de alunos também não se altera funcionário nem se cria admin
        self.denied(self.patch(client, f"users/{boss['user_id']}/", {"password": "Outra#Senha99"}), 404)
        self.denied(self.post(self.ana, "users/", {"gym_id": self.gym, "full_name": "x", "level": "admin"}))
        self.denied(self.post(client, "companies/", {}), 403)

    def test_reallocate_dismiss_and_role_template(self):
        role = self.ok(self.post(self.ana, "roles/", {"name": "Prof", "permissions": ["alunos.ver"]}))
        row = self.new_staff(self.ana, "p@t.com", ["vendas.ver"], role=role["id"])
        self.assertEqual(row["permissions"], ["vendas.ver"])
        body = {"gym_id": self.gym, "full_name": "q", "email": "q@t.com", "password": PASSWORD, "role": role["id"]}
        self.assertEqual(self.ok(self.post(self.ana, "staff/", body))["permissions"], ["alunos.ver"])
        self.ok(self.patch(self.ana, f"staff/{row['id']}/", {"gym_id": self.gym2}))
        staff = self.login("p@t.com")
        self.assertEqual([g["id"] for g in staff.session_data["gyms"]], [self.gym2])
        # Inativar derruba a sessão aberta e o login; reativar devolve o acesso
        self.ok(self.patch(self.ana, f"staff/{row['id']}/", {"status": "inactive"}))
        self.denied(staff.get("/api/sales/"), 401)
        self.denied(self.post(APIClient(), "auth/refresh/", {"refresh": staff.session_data["refresh"]}), 401)
        self.denied(self.post(APIClient(), "auth/login/", {"login": "p@t.com", "password": PASSWORD}), 403)
        self.assertEqual(self.ok(self.ana.get(f"/api/staff/{row['id']}/"))["status"], "inactive")
        self.ok(self.patch(self.ana, f"staff/{row['id']}/", {"status": "active"}))
        self.login("p@t.com")
        # Excluir libera o e-mail para um novo cadastro
        self.ok(self.ana.delete(f"/api/staff/{row['id']}/"))
        self.denied(self.post(APIClient(), "auth/login/", {"login": "p@t.com", "password": PASSWORD}), 401)
        self.new_staff(self.ana, "p@t.com", [])


class SessionTest(ApiTest):
    def test_change_password_ends_other_sessions(self):
        other = self.login("ana@t.com")
        self.denied(self.post(self.ana, "auth/change-password/", {"current_password": "x", "new_password": "Nova#Senha88"}))
        self.denied(self.post(self.ana, "auth/change-password/", {"current_password": PASSWORD, "new_password": "123"}))
        self.ok(self.post(self.ana, "auth/change-password/", {"current_password": PASSWORD, "new_password": "Nova#Senha88"}))
        self.denied(other.get("/api/auth/me/"), 401)
        self.login("ana@t.com", "Nova#Senha88")

    def test_login_is_rate_limited(self):
        body = {"login": "ana@t.com", "password": "errada"}
        codes = [self.post(APIClient(), "auth/login/", body).status_code for _ in range(12)]
        self.assertIn(429, codes)

    def test_hash_command_fixes_plain_text_and_keeps_hashes(self):
        from django.core.management import call_command

        plain = User.objects.create(full_name="x", level="client", password="senha123")
        before = User.objects.get(email="ana@t.com").password
        call_command("hash_existing_password", stdout=StringIO())
        plain.refresh_from_db()
        self.assertNotEqual(plain.password, "senha123")
        self.assertEqual(User.objects.get(email="ana@t.com").password, before)


class DocsTest(ApiTest):
    def test_swagger_describes_every_route(self):
        docs = APIClient().get("/swagger.json/")
        self.assertEqual(docs.status_code, 200)
        for path in ("/staff/", "/sales/", "/payments/generate/", "/reports/{name}/"):
            self.assertIn(path, docs.content.decode())

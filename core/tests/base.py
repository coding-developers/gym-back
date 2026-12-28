from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from rest_framework.test import APIClient, APITestCase

from gym.models import User
from tenants.models import Tenant

PASSWORD = "Tatame#2027"
CNPJ_A, CNPJ_B, CNPJ_C = "11.222.333/0001-81", "11.444.777/0001-61", "12ABC34501DE35"


class ApiTest(APITestCase):
    """Dois admins (Ana com duas academias, Beto com uma) e atalhos de requisição."""

    def setUp(self):
        cache.clear()
        self.ana = self.login(self.make_admin("ana@t.com"))
        self.beto = self.login(self.make_admin("beto@t.com"))
        self.gym = self.new_gym(self.ana, "Ana Centro", CNPJ_A)
        self.gym2 = self.new_gym(self.ana, "Ana Norte", CNPJ_B)
        self.gym_beto = self.new_gym(self.beto, "Beto", CNPJ_A)

    def make_admin(self, email):
        tenant = Tenant.objects.create(name=email, domain=email.replace("@", "."))
        return User.objects.create(
            email=email, full_name=email, level="admin", tenant_id=tenant.pk, password=make_password(PASSWORD)
        ).email

    def login(self, email, password=PASSWORD):
        data = self.ok(APIClient().post(
            "/api/auth/login/", {"login": email, "password": password}, format="json"
        ))
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {data['access']}")
        client.session_data = data
        return client

    def ok(self, response, status=None):
        if status:
            self.assertEqual(response.status_code, status, response.content)
        else:
            self.assertLess(response.status_code, 300, response.content)
        return response.json()["data"]

    def denied(self, response, status=400):
        self.assertEqual(response.status_code, status, response.content)
        return response.json()["message"]

    def post(self, client, url, body=None):
        return client.post(f"/api/{url}", body or {}, format="json")

    def patch(self, client, url, body):
        return client.patch(f"/api/{url}", body, format="json")

    def new_gym(self, client, name, cnpj):
        return self.ok(self.post(client, "companies/", {
            "name": name, "document": cnpj, "email": "g@t.com", "city": "Recife", "state": "pe",
        }))["id"]

    def new_staff(self, client, email, permissions, gym=None, **extra):
        return self.ok(self.post(client, "staff/", {
            "gym_id": gym or self.gym, "full_name": email, "email": email, "password": PASSWORD,
            "permissions": permissions, **extra,
        }))

    def new_modality(self, client=None, gym=None, **extra):
        return self.ok(self.post(client or self.ana, "modalities/", {
            "gym_id": gym or self.gym, "name": "Jiu-jitsu", "price": "200.00", **extra,
        }))

    def new_student(self, client=None, gym=None, **extra):
        return self.ok(self.post(client or self.ana, "students/", {
            "gym_id": gym or self.gym, "full_name": "Aluno", **extra,
        }))

    def new_product(self, client=None, gym=None, **extra):
        return self.ok(self.post(client or self.ana, "products/", {
            "gym_id": gym or self.gym, "name": "Água", "price": "5.00", "cost_price": "2.00",
            "stock": 10, **extra,
        }))

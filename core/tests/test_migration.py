from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class AdoptExistingDataTest(TransactionTestCase):
    """Os dados da versão anterior continuam acessíveis depois da migração."""

    BEFORE = [
        ("administrative", "0003_rename_company_id_staff_gym_id"),
        ("company", "0002_remove_company_payment_fields"),
        ("financial", "0003_rename_company_id_gym_id"),
        ("gym", "0013_merge"),
        ("modalities", "0003_rename_company_id_modality_gym_id"),
        ("products", "0002_rename_company_id_product_gym_id"),
    ]

    def test_migrate(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(self.BEFORE)
        old = executor.loader.project_state(self.BEFORE).apps
        get = old.get_model
        a, b = (get("company", "Company").objects.create(name=n, email="x@t.com") for n in "ab")
        user = get("gym", "User").objects
        ana = user.create(gym_id=a.pk, full_name="ana", email="Ana@t.com", password="x", level="admin", status=None)
        beto = user.create(gym_id=b.pk, full_name="beto", email="b@t.com", password="x", level="admin")
        prof = user.create(gym_id=b.pk, full_name="prof", email="p@t.com", password="x", level="personal")
        category = get("products", "Category").objects.create(name="Bebidas")
        products = [
            get("products", "Product").objects.create(gym_id=g.pk, name="Água", price=5, category=category)
            for g in (a, b)
        ]
        move = get("financial", "ProductTransaction").objects
        move.create(gym_id=a.pk, product_id=products[0].pk, type="saida", quantity=2, unit_price=5, total=10)
        move.create(gym_id=a.pk, product_id=products[0].pk, type="saida", quantity=-3, unit_price=5, total=-15)
        move.create(gym_id=a.pk, product_id=products[0].pk, type="entrada", quantity=9, unit_price=2, total=18)

        executor = MigrationExecutor(connection)
        executor.migrate(latest)

        from administrative.models import Staff
        from company.models import Company
        from financial.models import ProductTransaction, Sale
        from gym.models import User
        from products.models import Product
        from tenants.models import Tenant

        tenants = [User.objects.get(pk=u.pk).tenant_id for u in (ana, beto)]
        self.assertNotIn(None, tenants)
        self.assertEqual(
            list(Company.objects.order_by("pk").values_list("tenant_id", flat=True)), tenants
        )
        self.assertEqual(User.objects.get(pk=prof.pk).tenant_id, tenants[1])
        self.assertEqual(list(Tenant.objects.order_by("pk").values_list("name", "domain")),
                         [("a", f"a-{ana.pk}.localhost"), ("b", f"b-{beto.pk}.localhost")])
        self.assertEqual(User.objects.get(pk=ana.pk).status, "active")
        owners = [Product.objects.get(pk=p.pk).category.tenant_id for p in products]
        self.assertEqual(owners, tenants)
        self.assertEqual(Staff.objects.get(user_id=prof.pk).permissions, [])
        sale = Sale.objects.get()
        self.assertEqual((sale.total, sale.items.get().product_name), (10, "Água"))
        self.assertEqual(ProductTransaction.objects.get(type="entrada").reason, "compra")

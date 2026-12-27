from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from company.models import Company
from financial.application.billing import generate_charges
from financial.application.sales import create_sale
from financial.models import Payment, Sale
from gym.enrollments import enroll
from gym.models import User, UserModality
from modalities.models import Modality
from products.models import Product


@skipUnless(connection.vendor == "postgresql", "SQLite não tem trava por linha")
class ConcurrencyTest(TransactionTestCase):
    def together(self, *calls):
        barrier = Barrier(len(calls))

        def run(call):
            try:
                barrier.wait()
                call()
                return True
            except ValidationError:
                return False
            finally:
                connection.close()

        with ThreadPoolExecutor(len(calls)) as pool:
            return list(pool.map(run, calls))

    def test_last_unit_last_place_and_double_generation(self):
        gym = Company.objects.create(name="x", email="x@t.com").pk
        a, b = (Product.objects.create(gym_id=gym, name=n, price=5, stock=1) for n in "ab")
        items = [{"product_id": a.pk, "quantity": 1}, {"product_id": b.pk, "quantity": 1}]

        def sell(order):
            return lambda: create_sale(gym_id=gym, items=order, seller_id=1)

        self.assertEqual(sorted(self.together(sell(items), sell(items[::-1]))), [False, True])
        self.assertEqual((Sale.objects.count(), Product.objects.get(pk=a.pk).stock), (1, 0))

        modality = Modality.objects.create(gym_id=gym, name="x", price=10, max_capacity=1)
        people = [User.objects.create(gym_id=gym, full_name="x", level="client", password="x") for _ in "ab"]
        self.together(*[lambda p=p: enroll(p, modality.pk) for p in people])
        self.assertEqual(UserModality.objects.filter(status="active").count(), 1)

        self.together(*[lambda: generate_charges([gym], timezone.localdate())] * 3)
        self.assertEqual(Payment.objects.count(), 1)

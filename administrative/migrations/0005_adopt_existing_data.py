"""Encaixa os dados que já existiam no modelo de dono, permissões e vendas."""
from django.db import migrations


def forwards(apps, schema_editor):
    User = apps.get_model("gym", "User")
    Company = apps.get_model("company", "Company")
    Category = apps.get_model("products", "Category")
    Product = apps.get_model("products", "Product")
    Role = apps.get_model("administrative", "Role")
    Staff = apps.get_model("administrative", "Staff")
    Sale = apps.get_model("financial", "Sale")
    SaleItem = apps.get_model("financial", "SaleItem")
    Movement = apps.get_model("financial", "ProductTransaction")

    # Academias: o dono é o admin vinculado a ela ou, se só houver um admin, ele.
    # Com mais de um admin e sem vínculo, ficam sem dono: use "criar_admin --assumir-academias".
    admins = User.objects.filter(level="admin", deleted_at__isnull=True).order_by("pk")
    only_admin = admins[0].pk if admins.count() == 1 else None
    for company in Company.objects.filter(owner_id__isnull=True):
        linked = admins.filter(gym_id=company.pk).values_list("pk", flat=True).first()
        company.owner_id = linked or only_admin
        company.save(update_fields=["owner_id"])

    # Tipos de produto: um por dono que já usa o tipo
    owner_of = dict(Company.objects.values_list("pk", "owner_id"))
    for category in Category.objects.filter(owner_id__isnull=True):
        products = Product.objects.filter(category_id=category.pk)
        owners = sorted({owner_of.get(p.gym_id) for p in products} - {None})
        category.owner_id = owners[0] if owners else only_admin
        category.save(update_fields=["owner_id"])
        for owner in owners[1:]:
            copy = Category.objects.create(
                owner_id=owner, name=category.name, description=category.description
            )
            gyms = [gym for gym, o in owner_of.items() if o == owner]
            products.filter(gym_id__in=gyms).update(category_id=copy.pk)
    Role.objects.filter(owner_id__isnull=True).update(owner_id=only_admin)

    # Funcionários cadastrados só como usuário ganham o registro, sem nenhuma permissão
    known = set(Staff.objects.values_list("user_id", flat=True))
    for user in User.objects.filter(level="personal", deleted_at__isnull=True).exclude(pk__in=known):
        if user.gym_id in owner_of:
            Staff.objects.create(user_id=user.pk, gym_id=user.gym_id, permissions=[])

    # Saídas antigas eram contadas como venda: viram vendas pagas. Entradas eram compras.
    Movement.objects.filter(type="entrada").update(reason="compra")
    names = {p.pk: p for p in Product.objects.select_related("category")}
    for old in Movement.objects.filter(type="saida", sale__isnull=True, quantity__gt=0):
        product = names.get(old.product_id)
        sale = Sale.objects.create(
            gym_id=old.gym_id, customer_id=old.user_id, status="paid", total=old.total,
            payment_method=old.payment_method, paid_at=old.created_at,
            created_at=old.created_at, notes=old.notes,
        )
        SaleItem.objects.create(
            sale=sale, product_id=old.product_id, quantity=old.quantity,
            product_name=product.name if product else f"Produto {old.product_id}",
            category_name=product.category.name if product and product.category else None,
            unit_price=old.unit_price, total=old.total,
        )
        old.sale, old.reason = sale, "venda"
        old.save(update_fields=["sale", "reason"])


class Migration(migrations.Migration):
    dependencies = [
        ("administrative", "0004_staff_permissions"),
        ("company", "0003_owner_and_registration"),
        ("financial", "0004_sales_entries_and_billing"),
        ("gym", "0014_student_profile_and_enrollment"),
        ("products", "0003_owner_and_stock_control"),
    ]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]

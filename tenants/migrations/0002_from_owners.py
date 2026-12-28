"""Cada admin dono de academias vira um cliente (tenant), com tudo o que era dele."""
from django.db import migrations
from django.utils.text import slugify


def forwards(apps, schema_editor):
    Tenant = apps.get_model("tenants", "Tenant")
    User = apps.get_model("gym", "User")
    Company = apps.get_model("company", "Company")
    owned = [Company, apps.get_model("administrative", "Role"), apps.get_model("products", "Category")]

    owners = set(User.objects.filter(level="admin", deleted_at__isnull=True).values_list("pk", flat=True))
    for model in owned:
        owners |= set(model.objects.filter(owner_id__isnull=False).values_list("owner_id", flat=True))
    people = User.objects.in_bulk(owners)
    for owner in sorted(owners):
        user = people.get(owner)
        gyms = Company.objects.filter(owner_id=owner, deleted_at__isnull=True)
        only_gym = gyms.first() if gyms.count() == 1 else None
        name = only_gym.name if only_gym else user.full_name if user else f"Cliente {owner}"
        slug = (slugify(name) or "cliente")[:30].strip("-")
        # Nomes curtos, repetidos ou reservados ganham o número do dono
        reserved = ("central", "www", "api", "app", "admin", "painel", "mail", "smtp", "ftp", "ns1", "ns2")
        if len(slug) < 2 or slug in reserved or Tenant.objects.filter(slug=slug).exists():
            slug = f"{slug}-{owner}"
        tenant = Tenant.objects.create(
            name=name[:100], slug=slug, contact_name=user.full_name if user else "",
            contact_email=(user.email if user else "") or "",
        )
        for model in owned:
            model.objects.filter(owner_id=owner).update(tenant_id=tenant.pk)
        User.objects.filter(pk=owner, level="admin").update(tenant_id=tenant.pk)
    for gym, tenant in Company.objects.filter(tenant_id__isnull=False).values_list("pk", "tenant_id"):
        User.objects.filter(gym_id=gym, tenant_id__isnull=True).update(tenant_id=tenant)


class Migration(migrations.Migration):
    dependencies = [
        ("tenants", "0001_initial"),
        ("company", "0004_tenant"),
        ("administrative", "0006_tenant"),
        ("products", "0004_tenant"),
        ("gym", "0015_tenant"),
    ]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]

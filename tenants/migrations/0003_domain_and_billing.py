"""O começo do endereço (slug) dá lugar ao domínio próprio do cliente."""
from django.db import migrations, models


def complete_domains(apps, schema_editor):
    # Provisório e válido só neste computador, até a central informar o domínio de verdade
    for tenant in apps.get_model("tenants", "Tenant").objects.exclude(domain__contains="."):
        tenant.domain += ".localhost"
        tenant.save(update_fields=["domain"])


class Migration(migrations.Migration):
    dependencies = [("tenants", "0002_from_owners")]
    operations = [
        migrations.RenameField("tenant", "slug", "domain"),
        migrations.AlterField("tenant", "domain", models.CharField(max_length=253, unique=True)),
        migrations.RunPython(complete_domains, migrations.RunPython.noop),
        migrations.AddField("tenant", "payment_method", models.CharField(blank=True, choices=[("pix", "Pix"), ("boleto", "Boleto"), ("card", "Cartão"), ("transfer", "Transferência")], default="", max_length=20)),
        migrations.AddField("tenant", "paid_until", models.DateField(blank=True, null=True)),
        migrations.AddField("tenant", "document", models.CharField(blank=True, default="", max_length=20, verbose_name="CPF ou CNPJ de cobrança")),
    ]

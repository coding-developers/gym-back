from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gym", "0015_tenant")]
    operations = [
        migrations.AddField("user", "username", models.CharField(blank=True, max_length=40, null=True)),
        migrations.AddConstraint("user", models.UniqueConstraint(
            condition=models.Q(("deleted_at__isnull", True)), fields=("tenant_id", "username"),
            name="unique_active_username_per_tenant",
        )),
    ]

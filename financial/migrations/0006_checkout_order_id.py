from django.db import migrations, models


class Migration(migrations.Migration):
    """Passagem para a API de Orders: a página passa a guardar o número da order."""

    dependencies = [("financial", "0005_online_payments")]

    operations = [
        migrations.AddField(
            model_name="checkout", name="order_id",
            field=models.CharField(db_index=True, default="", max_length=40),
            preserve_default=False,
        ),
    ]

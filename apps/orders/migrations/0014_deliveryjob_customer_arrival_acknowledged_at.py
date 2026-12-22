from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('orders', '0013_deliveryjob_customer_confirmed_at_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='deliveryjob',
            name='customer_arrival_acknowledged_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]

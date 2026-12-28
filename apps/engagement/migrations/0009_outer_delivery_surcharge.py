from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('engagement', '0008_chef_profile')]

    operations = [
        migrations.AddField(
            model_name='restaurantprofile',
            name='outer_delivery_surcharge',
            field=models.DecimalField(max_digits=8, decimal_places=2, default=0),
        ),
    ]

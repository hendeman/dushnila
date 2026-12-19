from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('pict', '0047_pict_ai_full_api_url'),
    ]

    operations = [
        migrations.AddField(
            model_name='pictaiimportsettings',
            name='proxy_check_url',
            field=models.URLField(default='https://httpbin.org/status/200', max_length=500),
        ),
    ]

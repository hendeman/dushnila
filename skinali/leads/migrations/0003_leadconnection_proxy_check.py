from django.db import migrations, models
from django.db.models import Q


def keep_existing_proxies(apps, schema_editor):
    connections = apps.get_model('leads', 'LeadConnection').objects.using(schema_editor.connection.alias)
    connections.filter(provider='telegram').filter(
        Q(use_environment=True) | ~Q(proxy_url_encrypted=''),
    ).update(proxy_enabled=True)


class Migration(migrations.Migration):
    dependencies = [
        ('leads', '0002_submission_ip_controls'),
    ]

    operations = [
        migrations.AddField(
            model_name='leadconnection',
            name='proxy_enabled',
            field=models.BooleanField(default=False, verbose_name='Использовать прокси'),
        ),
        migrations.AddField(
            model_name='leadconnection',
            name='proxy_check_url',
            field=models.URLField(default='https://httpbin.org/status/200', editable=False, max_length=500),
        ),
        migrations.RunPython(keep_existing_proxies, migrations.RunPython.noop),
    ]

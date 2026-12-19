import re

from django.db import migrations, models


def save_full_urls(apps, schema_editor):
    model = apps.get_model('pict', 'PictAIModel')
    chat_models = model.objects.using(schema_editor.connection.alias).filter(api_type='chat_completions')
    legacy_cloudflare_url = re.compile(
        r'(https://api\.cloudflare\.com/client/v4/accounts/[0-9a-f]{32}/ai)/run/[^?#]+', re.IGNORECASE,
    )
    suffix = '/chat/completions'
    for pk, url in chat_models.exclude(base_url='').values_list('pk', 'base_url'):
        full_url = url.rstrip('/')
        if match := legacy_cloudflare_url.fullmatch(full_url):
            full_url = f'{match[1]}/v1'
        if not full_url.endswith(suffix):
            full_url += suffix
        chat_models.filter(pk=pk).update(base_url=full_url)


class Migration(migrations.Migration):
    dependencies = [
        ('pict', '0046_pict_ai_request_options'),
    ]

    operations = [
        migrations.AlterField(
            model_name='pictaimodel',
            name='base_url',
            field=models.URLField(blank=True, default='', max_length=520, verbose_name='Полный URL API'),
        ),
        migrations.RunPython(save_full_urls, migrations.RunPython.noop),
    ]

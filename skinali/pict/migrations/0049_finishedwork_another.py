from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('pict', '0048_pict_ai_proxy_check_url'),
    ]

    operations = [
        migrations.AddField(
            model_name='finishedwork',
            name='another',
            field=models.BooleanField(default=False, verbose_name='Чужая работа'),
        ),
    ]

from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.forms.models import model_to_dict
from django.test import TestCase
from django.urls import reverse

from . import tests as admin_tests
from .models import CalculatorService, CalculatorSettings, CalculatorTariffs, TARIFF_HINT_FIELDS
from .test_calculation import CalculationFixture
from .widgets import CalculatorHintWidget


class CalculatorHintTests(CalculationFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.owner = get_user_model().objects.create_superuser('hint-owner', password=None)

    def setUp(self):
        CalculatorSettings.objects.update(is_enabled=True)
        self.tariffs_url = reverse('admin:calculator_calculatortariffs_change', args=[self.settings.pk])

    def clear_hints(self, value=''):
        CalculatorTariffs.objects.update(**dict.fromkeys(TARIFF_HINT_FIELDS, value))
        CalculatorService.objects.update(hint=value)

    def test_migration_preserves_previous_hints_and_new_service_has_no_default_hint(self):
        self.settings.refresh_from_db()
        self.assertTrue(all(getattr(self.settings, name) for name in TARIFF_HINT_FIELDS))
        self.assertIn('6000 мм', self.settings.panels_hint)
        self.assertTrue(all(CalculatorService.objects.values_list('hint', flat=True)))
        self.assertEqual(self.settings.services.get(code='measurement').hint,
                         '<p>Эта услуга включена в стоимость. Доплата не начисляется.</p>')
        service = CalculatorService.objects.create(settings=self.settings, name='Новая услуга')
        self.assertEqual(service.hint, '')

    def test_blank_and_whitespace_hints_hide_every_question_mark(self):
        for value in ('', ' \t\n ', '<p>&nbsp;<br></p>'):
            with self.subTest(value=value):
                self.clear_hints(value)
                response = self.client.get(reverse('price'))
                self.assertNotContains(response, '<details class="price-hint"')
                self.assertNotContains(response, 'class="price-hint__shape"')
                self.assertEqual(response.context['calculator_config']['panels_hint'], '')
                self.assertTrue(all(not item['hint'] for item in response.context['calculator_config']['services']))

    def test_saved_hints_render_for_each_parameter_without_built_in_fallback(self):
        self.clear_hints()
        for field in TARIFF_HINT_FIELDS:
            with self.subTest(field=field):
                CalculatorTariffs.objects.update(**{field: f'  Описание {field}  '})
                response = self.client.get(reverse('price'))
                self.assertContains(response, f'Описание {field}')
                self.assertContains(response, '<details class="price-hint"', count=1)
                CalculatorTariffs.objects.update(**{field: ''})
        for code in ('backlight', 'measurement'):
            with self.subTest(service=code):
                self.settings.services.filter(code=code).update(hint=f'Описание услуги {code}')
                response = self.client.get(reverse('price'))
                self.assertContains(response, f'Описание услуги {code}')
                self.assertContains(response, '<details class="price-hint"', count=1)
                self.settings.services.filter(code=code).update(hint='')

    def test_migration_preserves_literal_markup_and_line_breaks(self):
        self.clear_hints()
        text = '<em>Буквальный текст</em>\r\nВторая строка'
        CalculatorTariffs.objects.update(panels_hint=text)
        self.settings.services.filter(code='measurement').update(hint=text)
        migration = import_module('calculator.migrations.0024_rich_hints')
        editor = SimpleNamespace(connection=connection)
        migration.format_hints(apps, editor)
        html = '<p>&lt;em&gt;Буквальный текст&lt;/em&gt;<br>Вторая строка</p>'
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.panels_hint, html)
        self.assertEqual(self.settings.services.get(code='measurement').hint, html)
        self.assertContains(self.client.get(reverse('price')), html, count=2)
        migration.unformat_hints(apps, editor)
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.panels_hint, text.replace('\r\n', '\n'))
        self.assertEqual(self.settings.services.get(code='measurement').hint, self.settings.panels_hint)

    def test_public_hints_render_allowed_formatting_and_clean_stored_html(self):
        self.clear_hints()
        text = ('<p style="font-size: 15px"><strong>Жирный</strong> <em>курсив</em></p>'
                '<ul><li>Пункт</li></ul><p><a href="/about/">Контакты</a></p>'
                '<img src="/media/articles/content/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.jpg" alt="Пример">')
        CalculatorTariffs.objects.update(glass_type_hint=text)
        self.settings.services.filter(code='measurement').update(hint=text)
        response = self.client.get(reverse('price'))
        self.assertContains(response, '<svg class="price-hint__shape" aria-hidden="true" focusable="false"><path /></svg>',
                            count=2, html=True)
        self.assertContains(response, '<p><strong>Жирный</strong> <em>курсив</em></p>', count=2)
        self.assertContains(response, '<ul><li>Пункт</li></ul>', count=2)
        self.assertContains(response, '<a href="/about/" rel="noopener noreferrer">Контакты</a>', count=2)
        self.assertContains(response, '\\u003Cstrong\\u003E')
        self.assertNotContains(response, 'style="font-size: 15px"')
        self.assertNotContains(response, '/media/articles/content/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.jpg')

    def test_tariffs_edit_fixed_hints_without_exposing_or_changing_service_hints(self):
        self.client.force_login(self.owner)
        response = self.client.get(self.tariffs_url)
        fields = response.context['adminform'].form.fields
        for field in TARIFF_HINT_FIELDS:
            self.assertIsInstance(fields[field].widget, CalculatorHintWidget)
            self.assertContains(response, f'aria-controls="id_{field}_dialog"')
        self.assertContains(response, 'data-quill-field', count=len(TARIFF_HINT_FIELDS))
        self.assertContains(response, 'data-quill-dialog>', count=len(TARIFF_HINT_FIELDS))
        self.assertContains(response, 'readonly data-quill-preview', count=len(TARIFF_HINT_FIELDS))
        self.assertContains(response, 'sitecontent/js/quill-editor.js')
        self.assertNotContains(response, 'data-quill-image')
        self.assertNotContains(response, 'name="services-0-hint"')
        for form in response.context['inline_admin_formsets'][0].formset.forms:
            self.assertNotIn('hint', form.fields)
        service_hints = dict(self.settings.services.values_list('pk', 'hint'))
        data = admin_tests.CalculatorAdminTests.settings_data(
            self, **{field: f' <p style="font-size: 15px"><strong>Новая подсказка {field}</strong></p> '
                     for field in TARIFF_HINT_FIELDS},
        )
        data['services-0-hint'] = 'Подменённая подсказка'
        self.assertEqual(self.client.post(self.tariffs_url, data).status_code, 302)
        self.settings.refresh_from_db()
        for field in TARIFF_HINT_FIELDS:
            self.assertEqual(getattr(self.settings, field), f'<p><strong>Новая подсказка {field}</strong></p>')
        self.assertEqual(dict(self.settings.services.values_list('pk', 'hint')), service_hints)
        self.assertTrue(LogEntry.objects.filter(
            user=self.owner, content_type__model='calculatortariffs', action_flag=CHANGE,
        ).exists())
        response = self.client.get(reverse('price'))
        self.assertContains(response, '<strong>Новая подсказка glass_type_hint</strong>')
        self.assertNotContains(response, 'Подменённая подсказка')
        data = admin_tests.CalculatorAdminTests.settings_data(
            self, **dict.fromkeys(TARIFF_HINT_FIELDS, '<p><br></p>'),
        )
        self.assertEqual(self.client.post(self.tariffs_url, data).status_code, 302)
        response = self.client.get(reverse('price'))
        self.assertEqual(response.context['calculator_config']['glass_type']['hint'], '')
        self.assertEqual(dict(self.settings.services.values_list('pk', 'hint')), service_hints)

    def test_service_editor_saves_and_clears_hint_for_included_service(self):
        self.client.force_login(self.owner)
        service = self.settings.services.get(code='measurement')
        url = reverse('admin:calculator_calculatorservice_change', args=[service.pk])
        add_url = reverse('admin:calculator_calculatorservice_add')
        for editor_url in (url, add_url):
            response = self.client.get(editor_url)
            self.assertIsInstance(response.context['adminform'].form.fields['hint'].widget, CalculatorHintWidget)
            self.assertContains(response, 'data-quill-field', count=1)
            self.assertContains(response, 'data-quill-dialog>', count=1)
            self.assertContains(response, 'name="hint"', count=1)
            self.assertNotContains(response, 'data-quill-image')
        for hint, expected in (
            ('<p><em>Подсказка из редактора услуги</em></p>', '<p><em>Подсказка из редактора услуги</em></p>'),
            ('<p><br></p>', ''),
        ):
            with self.subTest(hint=hint):
                values = {**model_to_dict(service), 'hint': hint}
                data = {name: 'on' if value is True else '' if value is False or value is None else str(value)
                        for name, value in values.items() if name not in ('id', 'settings', 'code', 'position')}
                self.assertEqual(self.client.post(url, data).status_code, 302)
                service.refresh_from_db()
                self.assertEqual(service.hint, expected)
        added_hint = '<p><u>Подсказка новой услуги</u></p>'
        self.assertEqual(self.client.post(add_url, {**data, 'name': 'Новая услуга', 'hint': added_hint}).status_code, 302)
        self.assertEqual(CalculatorService.objects.get(name='Новая услуга').hint, added_hint)
        self.assertTrue(LogEntry.objects.filter(
            user=self.owner, content_type__model='calculatorservice', object_id=str(service.pk), action_flag=CHANGE,
        ).exists())

    def test_decoration_hint_link_without_scheme_is_saved_and_clickable(self):
        self.client.force_login(self.owner)
        data = admin_tests.CalculatorAdminTests.settings_data(
            self, decoration_type_hint=(
                '<p class="ql-lineheight-125">УФ-печать '
                '<a href="odium.by/skinali/" target="_blank">изображения</a></p>'
            ),
        )
        self.assertEqual(self.client.post(self.tariffs_url, data).status_code, 302)
        self.settings.refresh_from_db()
        hint = (
            '<p class="ql-lineheight-125">УФ-печать '
            '<a href="https://odium.by/skinali/" target="_blank" rel="noopener noreferrer">изображения</a></p>'
        )
        self.assertHTMLEqual(self.settings.decoration_type_hint, hint)
        self.assertContains(self.client.get(reverse('price')), hint, html=True)

    def test_hint_preview_keeps_line_breaks_and_renders_markup_as_plain_text(self):
        widget = CalculatorHintWidget(attrs={'id': 'id_hint', 'rows': 3, 'cols': 60})
        html = widget.render('hint', '<p><strong>Первая</strong><br>Вторая &lt;строка&gt;</p><p>Третья</p>')
        self.assertIn('readonly data-quill-preview>Первая\nВторая &lt;строка&gt;\nТретья</textarea>', html)
        self.assertIn('&lt;strong&gt;Первая&lt;/strong&gt;', html)

    def test_model_and_admin_form_reject_hints_longer_than_2000_characters(self):
        service = self.settings.services.get(code='measurement')
        at_limit = f'<p><strong>{"x" * 2000}</strong></p>'
        service.hint = at_limit
        service.save()
        self.assertEqual(service.hint, at_limit)
        for instance, field in ((self.settings, name) for name in TARIFF_HINT_FIELDS):
            with self.subTest(field=field):
                setattr(instance, field, 'x' * 2001)
                with self.assertRaises(ValidationError):
                    instance.save()
                instance.refresh_from_db()
        service.hint = 'x' * 2001
        with self.assertRaises(ValidationError):
            service.save()
        self.client.force_login(self.owner)
        response = self.client.post(self.tariffs_url, admin_tests.CalculatorAdminTests.settings_data(
            self, glass_type_hint='x' * 2001,
        ))
        self.assertEqual(response.status_code, 200)
        self.assertIn('glass_type_hint', response.context['adminform'].form.errors)

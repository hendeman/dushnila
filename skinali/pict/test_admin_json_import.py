import json
from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from PIL import Image

from pict.models import Category, Color, Pict, PictImportSettings, TagAlias, TagPict


class PictAdminJsonImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.editor = users.create_user(username='editor', is_staff=True)
        cls.editor.user_permissions.add(*Permission.objects.filter(codename__in=['add_pict', 'view_pict']))
        cls.viewer = users.create_user(username='viewer', is_staff=True)
        cls.viewer.user_permissions.add(Permission.objects.get(codename='view_pict'))
        cls.admin = users.create_superuser(username='catalog-admin')
        cls.color = Color.objects.create(color='Розовый', slug_color='rozovyj')
        cls.category = Category.objects.create(cat='Цветы', slug='flowers')
        cls.tag = TagPict.objects.create(tag='Цветы', slug='flowers')
        TagAlias.objects.create(alias='цветок', tag=cls.tag)
        Pict.objects.create(name=900, alt='Исходное изображение', photo='')

    def setUp(self):
        self.client.force_login(self.editor)
        self.settings_url = reverse('admin:pict_pict_import_settings')
        self.prepare_url = reverse('admin:pict_pict_prepare_import')
        self.add_url = reverse('admin:pict_pict_add')
        self.list_url = reverse('admin:pict_pict_changelist')

    def configure(self, fields, create_tags=False):
        return self.client.post(self.settings_url, {
            'enabled_fields': fields,
            'create_missing_tags': create_tags,
        })

    def prepare(self, data):
        return self.client.post(self.prepare_url, data, content_type='application/json')

    def add_data(self, token):
        stream = BytesIO()
        Image.new('RGB', (1, 1)).save(stream, format='PNG')
        return {
            'name': 901,
            'alt': 'Цветущая сакура',
            'photo': SimpleUploadedFile('sakura.png', stream.getvalue(), content_type='image/png'),
            'color': [self.color.pk],
            'cat': [self.category.pk],
            'tags': [self.tag.pk],
            '_import_tag_token': token,
            '_import_photo_name': 'sakura.png',
            '_addanother': '1',
        }

    def test_defaults_and_shared_settings_with_add_permission(self):
        response = self.client.get(self.settings_url)
        self.assertContains(response, 'Копировать JSON')
        self.assertEqual(response.context['form']['enabled_fields'].value(), [])
        self.assertContains(response, '<div id="pict-import-tag-setting" hidden>')
        self.assertNotContains(response, 'checked')
        self.assertContains(self.client.get(self.list_url), self.settings_url)
        add_form = self.client.get(self.add_url)
        self.assertContains(add_form, 'Импорт JSON')
        self.assertContains(add_form, 'Будут созданы новые теги:')
        self.assertEqual(self.prepare({'alt': 'Текст'}).json()['values'], {})
        self.assertEqual(self.configure(['alt', 'tags'], create_tags=True).status_code, 302)

        self.client.force_login(self.admin)
        response = self.client.get(self.settings_url)
        self.assertEqual(response.context['form']['enabled_fields'].value(), ['alt', 'tags'])
        self.assertContains(response, '<div id="pict-import-tag-setting">')
        html = response.content.decode()
        setting_position = html.index('id="pict-import-tag-setting"')
        self.assertLess(html.index('value="tags"'), setting_position)
        self.assertLess(setting_position, html.index('value="page_description"'))
        self.assertTrue(PictImportSettings.current().allows_new_tags)
        self.assertEqual(PictImportSettings.objects.count(), 1)

    def test_view_permission_cannot_use_import_endpoints(self):
        self.client.force_login(self.viewer)
        self.assertNotContains(self.client.get(self.list_url), self.settings_url)
        self.assertEqual(self.client.get(self.settings_url).status_code, 403)
        self.assertEqual(self.configure(['alt']).status_code, 403)
        self.assertEqual(self.prepare({'alt': 'Текст'}).status_code, 403)

    def test_requests_require_csrf_for_settings_and_preparation(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.editor)
        self.assertEqual(client.post(self.settings_url, {'enabled_fields': ['alt']}).status_code, 403)
        self.assertEqual(client.post(self.prepare_url, {}, content_type='application/json').status_code, 403)

    def test_syntax_error_reports_its_cause_and_position(self):
        examples = (
            ('{\n  "cat": [\n    "Цветы",\n  ]\n}', 'строка 3, столбец 12. Удалите запятую после последнего элемента.'),
            ('{\n  "alt" "Текст"\n}', 'строка 2, столбец 9. Ожидалось двоеточие после ключа.'),
        )
        for source, expected in examples:
            with self.subTest(source=source):
                response = self.prepare(source.encode('utf-8'))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {'error': f'Ошибка JSON, {expected}'})

    def test_encoding_error_is_distinct_from_an_invalid_root(self):
        source = '{"alt": "Цветы"}'
        response = self.prepare(source.encode('cp1251'))
        self.assertEqual(response.status_code, 400)
        self.assertIn('кодировке UTF-8', response.json()['error'])
        self.assertEqual(self.prepare(source.encode('utf-8-sig')).status_code, 200)

        response = self.prepare([])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'error': 'Файл должен содержать объект JSON с полями изображения.'})

    def test_prepare_validates_independently_and_resolves_references(self):
        self.configure(['name', 'alt', 'photo', 'color', 'cat', 'tags', 'is_popular', 'seo_title'], create_tags=True)
        response = self.prepare({
            'name': 'abc',
            'alt': '  Ветка сакуры  ',
            'photo': 'sakura.png',
            'color': ['  РОЗОВЫЙ ', 'нет такого', False],
            'cat': ['Нет такой', ' цВЕТЫ '],
            'tags': [' ЦВЕТОК ', 'цветы', 'Сакура', 'сакура', '\ud800'],
            'is_popular': False,
            'is_published': True,
            'seo_title': 'Я' * 201,
        })
        self.assertEqual(response.status_code, 200)
        proposal = response.json()
        self.assertEqual(proposal['values'], {
            'alt': 'Ветка сакуры', 'photo': 'sakura.png', 'is_popular': False,
            'color': [self.color.pk], 'cat': [self.category.pk], 'tags': [self.tag.pk],
        })
        self.assertEqual(set(proposal['errors']), {'name', 'color', 'tags', 'seo_title'})
        self.assertEqual(proposal['new_tags'], ['Сакура'])
        self.assertTrue(proposal['tag_token'])
        self.assertFalse(TagPict.objects.filter(tag='Сакура').exists())

    def test_empty_unknown_and_disabled_values_do_not_replace_fields(self):
        self.configure(['name', 'alt', 'photo', 'color', 'cat', 'tags'])
        response = self.prepare({
            'name': 900, 'alt': '   ', 'photo': '../sakura.png',
            'color': [], 'cat': ['Другая категория'], 'tags': ['Другое слово'],
        })
        self.assertEqual(response.json()['values'], {})
        self.assertEqual(set(response.json()['errors']), {'name', 'photo'})
        self.assertEqual(response.json()['new_tags'], [])
        self.assertEqual(self.prepare([]).status_code, 400)
        self.assertEqual(self.client.get(self.prepare_url).status_code, 405)

    def test_add_and_add_another_only_create_tags_after_a_valid_save(self):
        self.configure(['tags', 'photo'], create_tags=True)
        TagPict.objects.create(tag='Другая тема', slug='sakura')
        token = self.prepare({'tags': ['Цветы', 'Сакура']}).json()['tag_token']
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            invalid = self.client.post(self.add_url, {**self.add_data(token), 'alt': ''})
            self.assertFormError(invalid.context['adminform'].form, 'alt', 'Обязательное поле.')
            self.assertEqual(invalid.context['pict_import']['new_tags'], ['Сакура'])
            self.assertEqual(invalid.context['pict_import']['photo'], 'sakura.png')
            self.assertFalse(TagPict.objects.filter(tag='Сакура').exists())

            response = self.client.post(self.add_url, self.add_data(token))
            self.assertRedirects(response, self.add_url)
            picture = Pict.objects.get(name=901)
            self.assertEqual(picture.photo.name, 'photos/tsvetushchaya-sakura-901.png')
            self.assertEqual(set(picture.tags.values_list('slug', flat=True)), {'flowers', 'sakura-2'})

    def test_new_tags_use_current_settings_and_are_scoped_to_the_editor(self):
        self.configure(['tags'], create_tags=True)
        token = self.prepare({'tags': ['Сакура']}).json()['tag_token']
        self.client.force_login(self.admin)
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            response = self.client.post(self.add_url, self.add_data(token))
            self.assertRedirects(response, self.add_url)
            self.assertFalse(TagPict.objects.filter(tag='Сакура').exists())

            self.client.force_login(self.editor)
            self.configure(['tags'], create_tags=False)
            response = self.client.post(self.add_url, {**self.add_data(token), 'name': 902})
            self.assertRedirects(response, self.add_url)
            self.assertFalse(TagPict.objects.filter(tag='Сакура').exists())

    def test_selected_new_tags_can_only_narrow_the_signed_list_and_survive_form_errors(self):
        self.configure(['tags'], create_tags=True)
        token = self.prepare({'tags': ['Лимон', 'Вода', 'Цитрус']}).json()['tag_token']
        selection = json.dumps(['Цитрус', 'Подмена', 'Лимон', 'Цитрус'])
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            invalid = self.client.post(self.add_url, {
                **self.add_data(token), '_import_selected_tags': selection, 'alt': '',
            })
            state = invalid.context['pict_import']
            self.assertEqual(state['new_tags'], ['Лимон', 'Цитрус'])
            self.assertEqual(json.loads(state['selected_tags']), state['new_tags'])
            self.assertContains(invalid, 'name="_import_selected_tags"')
            self.assertEqual(TagPict.objects.count(), 1)
            saved = self.client.post(self.add_url, {
                **self.add_data(state['tag_token']), '_import_selected_tags': state['selected_tags'],
            })
            self.assertRedirects(saved, self.add_url)
            tags = Pict.objects.get(name=901).tags.values_list('tag', flat=True)
            self.assertEqual(set(tags), {'Цветы', 'Лимон', 'Цитрус'})
            self.assertFalse(TagPict.objects.filter(tag__in=['Вода', 'Подмена']).exists())

    def test_empty_or_broken_tag_selection_never_restores_removed_suggestions(self):
        self.configure(['tags'], create_tags=True)
        token = self.prepare({'tags': ['Лимон']}).json()['tag_token']
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            for number, selection in enumerate(('[]', 'invalid', '[{}]', '["Подмена"]'), start=901):
                with self.subTest(selection=selection):
                    saved = self.client.post(self.add_url, {
                        **self.add_data(token), 'name': number, '_import_selected_tags': selection,
                    })
                    self.assertRedirects(saved, self.add_url)
                    self.assertEqual(TagPict.objects.count(), 1)

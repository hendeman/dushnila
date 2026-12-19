import base64
import json
from io import BytesIO
from unittest.mock import patch

import requests
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from leads.secrets import decrypt_secret, encrypt_secret
from pict.models import Category, Color, Pict, PictAIImportSettings, PictAIModel, PictImportSettings, TagPict


@override_settings(LEAD_DELIVERY_ENCRYPTION_KEYS=(Fernet.generate_key().decode('ascii'),))
class PictAIImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.editor = users.create_user(username='image-editor', is_staff=True)
        cls.editor.user_permissions.add(*Permission.objects.filter(codename__in=['add_pict', 'view_pict']))
        cls.viewer = users.create_user(username='image-viewer', is_staff=True)
        cls.viewer.user_permissions.add(Permission.objects.get(codename='view_pict'))
        cls.color = Color.objects.create(color='Розовый', slug_color='pink')
        cls.category = Category.objects.create(cat='Цветы', slug='flowers')
        cls.tag = TagPict.objects.create(tag='цветы', slug='flowers')
        Pict.objects.create(name=900, alt='Исходное изображение')
        PictImportSettings.objects.create(
            enabled_fields=['alt', 'name', 'photo', 'color', 'cat', 'tags', 'is_published', 'is_popular'],
            create_missing_tags=True,
        )

    def setUp(self):
        self.client.force_login(self.editor)
        self.settings_url = reverse('admin:pict_pict_ai_import')
        self.generate_url = reverse('admin:pict_pict_ai_generate')
        self.context_url = reverse('admin:pict_pict_ai_context')

    def model(self, api=PictAIModel.API.GEMINI):
        return PictAIModel.objects.create(
            name='Каталог', api_type=api, model_id='gemini-flash' if api == 'gemini' else 'qwen3-vl-plus',
            base_url='' if api == 'gemini' else 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions',
            api_key_encrypted=encrypt_secret('fake-api-key'),
        )

    def generate(self, model, filename='00887_Skinali-14111_.jpg', **params):
        with BytesIO() as data:
            Image.new('RGB', (4, 2), 'pink').save(data, format='JPEG')
            upload = SimpleUploadedFile(filename, data.getvalue(), content_type='image/jpeg')
        return self.client.post(self.generate_url, {'model': model.pk, 'image': upload, **params})

    def save_request_body(self, model, request_body):
        return self.client.post(reverse('admin:pict_pict_ai_model_change', args=[model.pk]), {
            'name': model.name, 'api_type': model.api_type, 'model_id': model.model_id,
            'base_url': model.base_url, 'request_body': request_body,
        })

    def test_staff_can_configure_models_and_view_the_saved_key(self):
        add_model = reverse('admin:pict_pict_ai_model_add')
        add_page = self.client.get(add_model)
        templates = add_page.context['body_templates']
        self.assertEqual(json.loads(add_page.context['form']['request_body'].value()), templates['gemini'])
        self.assertEqual(templates['gemini']['contents'][0]['parts'][0]['text'], '<общий контекст>')
        self.assertEqual(templates['chat_completions']['response_format'], {'type': 'json_object'})
        self.assertContains(add_page, 'id="pict-ai-reset-request-body"')
        changelist = self.client.get(reverse('admin:pict_pict_changelist')).content.decode()
        self.assertLess(changelist.index(self.settings_url), changelist.index(reverse('admin:pict_pict_import_settings')))
        data = {
            'name': 'Модель Gemini', 'api_type': 'gemini',
            'model_id': 'models/gemini-flash', 'base_url': '', 'api_key': 'fake-api-key',
        }
        self.assertRedirects(self.client.post(add_model, data), self.settings_url)
        model = PictAIModel.objects.get()
        self.assertEqual(model.model_id, 'gemini-flash')
        self.assertNotEqual(model.api_key_encrypted, 'fake-api-key')
        change = reverse('admin:pict_pict_ai_model_change', args=[model.pk])
        change_page = self.client.get(change)
        self.assertContains(change_page, 'value="fake-api-key"')
        self.assertContains(
            change_page, 'placeholder="https://generativelanguage.googleapis.com/v1beta/models/gemini-flash:generateContent"',
        )
        self.assertIn('no-store', change_page.headers['Cache-Control'])
        self.assertContains(change_page, 'Посмотреть и изменить тело запроса (JSON)')
        body_json = change_page.context['form']['request_body'].value()
        body = json.loads(body_json)
        self.assertEqual(body['contents'][0]['parts'][0]['text'], '<общий контекст>')
        self.assertEqual(body['contents'][0]['parts'][1]['inlineData']['data'], '<изображение в Base64>')
        self.assertNotIn('fake-api-key', body_json)
        settings_page = self.client.get(self.settings_url)
        self.assertContains(settings_page, 'Протестировать')
        self.assertContains(settings_page, 'Полный ответ API')
        self.assertContains(settings_page, 'Диагностика запроса')
        self.assertContains(
            settings_page,
            '<button type="button" class="pict-ai-test-close" data-close-dialog aria-label="Закрыть">×</button>',
            html=True, count=1,
        )
        self.assertNotContains(settings_page, '>Закрыть</button>')
        self.assertNotContains(settings_page, 'fake-api-key')
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(change).status_code, 403)
        self.client.force_login(self.editor)
        self.assertRedirects(self.client.post(change, {**data, 'api_key': '', 'name': 'Gemini'}), self.settings_url)
        model.refresh_from_db()
        self.assertEqual(model.name, 'Gemini')
        self.assertEqual(decrypt_secret(model.api_key_encrypted), 'fake-api-key')
        add_image = self.client.get(reverse('admin:pict_pict_add'))
        self.assertContains(add_image, 'Использовать ИИ')
        self.assertContains(add_image, 'id="pict-ai-fields-dialog"')
        self.assertContains(add_image, 'id="pict-ai-all-fields"')

        delete = reverse('admin:pict_pict_ai_model_delete', args=[model.pk])
        self.assertContains(self.client.get(delete), 'Удалить модель')
        self.assertTrue(PictAIModel.objects.filter(pk=model.pk).exists())
        self.assertRedirects(self.client.post(delete), self.settings_url)
        self.assertFalse(PictAIModel.objects.exists())

    def test_views_require_add_permission_and_csrf(self):
        urls = [
            self.settings_url, self.context_url, self.generate_url, reverse('admin:pict_pict_ai_model_add'),
        ]
        self.client.force_login(self.viewer)
        self.assertNotContains(self.client.get(reverse('admin:pict_pict_changelist')), 'Настройка ИИ импорта')
        for url in urls:
            self.assertEqual(self.client.post(url).status_code, 403)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.editor)
        for url in (self.settings_url, self.context_url, self.generate_url):
            self.assertEqual(client.post(url).status_code, 403)

    def test_temporary_field_choices_are_scoped_to_the_image_add_form(self):
        self.editor.user_permissions.add(Permission.objects.get(codename='change_pict'))
        self.model()
        add = reverse('admin:pict_pict_add')
        script = 'skinali/js/admin-ai-field-choices.js'
        page = self.client.get(add)
        self.assertContains(page, script, count=1)
        self.assertContains(page, 'data-bound="false"')
        self.assertContains(page, 'skinali/js/admin-image-preview.js', count=1)
        self.assertContains(page, 'skinali/js/admin-seo-fields.js', count=1)
        self.assertContains(self.client.post(add, {'alt': 'Мой текст'}), 'data-bound="true"')
        self.assertNotContains(self.client.get(add, {'_popup': '1'}), 'id="pict-ai-import"')
        for url in (
            reverse('admin:pict_pict_changelist'),
            reverse('admin:pict_pict_change', args=[Pict.objects.get(name=900).pk]),
        ):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, script, count=1)
                self.assertNotContains(page, 'id="pict-ai-import"')

    def test_default_model_uses_the_first_row_when_there_is_no_saved_choice(self):
        add_image = reverse('admin:pict_pict_add')
        empty_page = self.client.get(add_image)
        self.assertContains(empty_page, 'Нет доступных моделей')
        self.assertNotContains(empty_page, 'id="pict-ai-model"')
        self.assertNotContains(empty_page, 'Сгенерировать заново')
        model = self.model()
        other = self.model(PictAIModel.API.CHAT_COMPLETIONS)
        other.name = 'Абрикос'
        other.save(update_fields=['name'])
        settings = PictAIImportSettings.objects.create(context='Пиши кратко.')
        selected = f'<option value="{model.pk}" selected>{model.name}</option>'
        fallback = f'<option value="{other.pk}" selected>{other.name}</option>'
        self.assertEqual(self.client.get(self.settings_url).context['default_model_id'], other.pk)
        self.assertContains(self.client.get(add_image), fallback, html=True)

        def save_choice(value):
            return self.client.post(self.settings_url, {'section': 'default_model', 'default_model': value})

        self.assertEqual(save_choice(model.pk).json(), {'default_model_id': model.pk})
        settings.refresh_from_db()
        self.assertEqual(settings.default_model_id, model.pk)
        self.assertEqual(settings.context, 'Пиши кратко.')
        settings_page = self.client.get(self.settings_url)
        self.assertEqual(settings_page.context['default_model_id'], model.pk)
        self.assertNotContains(settings_page, 'Без модели по умолчанию')
        self.assertNotContains(settings_page, 'Сохранить выбор')
        self.assertContains(self.client.get(add_image), selected, html=True)

        self.assertEqual(save_choice('missing').status_code, 400)
        self.assertEqual(save_choice('').status_code, 400)
        self.assertEqual(PictAIImportSettings.current().default_model_id, model.pk)

        self.assertRedirects(
            self.client.post(reverse('admin:pict_pict_ai_model_delete', args=[model.pk])), self.settings_url,
        )
        self.assertIsNone(PictAIImportSettings.current().default_model_id)
        self.assertEqual(self.client.get(self.settings_url).context['default_model_id'], other.pk)
        self.assertContains(self.client.get(add_image), fallback, html=True)

    def test_global_context_preview_and_proxy_are_independent(self):
        response = self.client.post(self.settings_url, {
            'section': 'proxy', 'proxy_address': '192.0.2.10:8443',
            'proxy_username': 'editor', 'proxy_password': 'secret-proxy',
        })
        self.assertRedirects(response, self.settings_url)
        saved = PictAIImportSettings.current()
        self.assertEqual(saved.proxy_url, 'http://192.0.2.10:8443')
        self.assertFalse(saved.proxy_enabled)
        self.assertNotEqual(saved.proxy_password_encrypted, 'secret-proxy')
        settings_response = self.client.get(self.settings_url)
        self.assertContains(settings_response, '<code>192.0.2.10:8443</code>', html=True)
        self.assertContains(settings_response, 'Проверить прокси')
        self.assertContains(settings_response, 'name="proxy_check_url"')
        self.assertContains(settings_response, 'value="https://httpbin.org/status/200"')
        self.assertContains(settings_response, 'data-timeout="10"')
        self.assertNotContains(settings_response, 'http://192.0.2.10:8443')
        self.assertNotContains(settings_response, 'secret-proxy')
        preview = self.client.post(self.context_url, {'action': 'preview', 'context': 'Пиши кратко.'}).json()['context']
        self.assertEqual(preview.splitlines(), [
            'Пиши кратко.', '', 'color — ["Розовый"]', 'cat — ["Цветы"]', 'tags — ["цветы"]',
        ])
        self.assertEqual(PictAIImportSettings.current().context, '')
        self.assertEqual(self.client.post(self.context_url, {'context': 'Пиши кратко.'}).status_code, 200)
        self.assertEqual(PictAIImportSettings.current().proxy_password_encrypted, saved.proxy_password_encrypted)
        self.assertEqual(self.client.get(self.context_url).json(), {'context': 'Пиши кратко.'})
        PictImportSettings.objects.update(enabled_fields=['alt', 'seo_title'])
        preview = self.client.post(self.context_url, {'action': 'preview', 'context': 'Свой текст.'}).json()['context']
        self.assertEqual(preview, 'Свой текст.')

    def test_request_body_rejects_invalid_json_and_can_clear_parameters(self):
        model = self.model(PictAIModel.API.CHAT_COMPLETIONS)
        model.request_options = {'temperature': 0.3}
        model.save(update_fields=['request_options'])
        for invalid, message in (
            ('{"temperature":', 'Ошибка JSON'),
            ('{"temperature":NaN}', 'недопустимое в JSON'),
            ('[]', 'одним JSON-объектом'),
            ('{"stream":true}', 'укажите "stream": false'),
        ):
            with self.subTest(invalid=invalid):
                response = self.save_request_body(model, invalid)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(any(message in error for error in response.context['form']['request_body'].errors))
                self.assertEqual(response.context['form']['request_body'].value(), invalid)
                model.refresh_from_db()
                self.assertEqual(model.request_options, {'temperature': 0.3})

        default_body = response.context['body_templates']['chat_completions']
        self.assertRedirects(self.save_request_body(model, json.dumps(default_body)), self.settings_url)
        model.refresh_from_db()
        self.assertEqual(model.request_options, {})

    def test_proxy_switch_preserves_settings_and_legacy_https_address(self):
        password = encrypt_secret('proxy-password')
        settings = PictAIImportSettings.objects.create(
            proxy_url='https://192.0.2.10:8443', proxy_username='editor',
            proxy_password_encrypted=password, proxy_enabled=True,
        )
        response = self.client.post(self.settings_url, {'section': 'proxy_enabled'})
        self.assertEqual(response.json(), {'proxy_enabled': False})
        settings.refresh_from_db()
        self.assertFalse(settings.proxy_enabled)
        self.assertEqual(settings.proxy_password_encrypted, password)

        response = self.client.post(self.settings_url, {
            'section': 'proxy', 'proxy_address': '192.0.2.10:8443', 'proxy_username': 'editor',
        })
        self.assertRedirects(response, self.settings_url)
        settings.refresh_from_db()
        self.assertEqual(settings.proxy_url, 'https://192.0.2.10:8443')
        self.assertEqual(settings.proxy_password_encrypted, password)
        self.assertFalse(settings.proxy_enabled)

        response = self.client.post(self.settings_url, {
            'section': 'proxy_enabled', 'proxy_enabled': '1',
        })
        self.assertEqual(response.json(), {'proxy_enabled': True})
        self.assertTrue(PictAIImportSettings.current().proxy_enabled)

        response = self.client.post(self.settings_url, {'section': 'proxy', 'proxy_address': ''})
        self.assertRedirects(response, self.settings_url)
        settings.refresh_from_db()
        self.assertFalse(settings.proxy_enabled)
        self.assertEqual(settings.proxy_url, '')
        self.assertEqual(settings.proxy_password_encrypted, '')

    def test_proxy_form_rejects_protocol_and_requires_address_before_enabling(self):
        default = self.client.get(self.settings_url)
        self.assertContains(default, 'Добавить прокси')
        self.assertContains(default, 'Использовать прокси')
        self.assertNotContains(default, 'Проверить прокси')
        self.assertNotContains(default, 'name="proxy_check_url"')
        response = self.client.post(self.settings_url, {'section': 'proxy_enabled', 'proxy_enabled': '1'})
        self.assertEqual(response.status_code, 400)
        for address in ('http://192.0.2.10:3128', 'proxy.example.com:3128', '192.0.2.10:65536'):
            with self.subTest(address=address):
                response = self.client.post(self.settings_url, {'section': 'proxy', 'proxy_address': address})
                self.assertContains(response, 'Укажите IP-адрес и порт')
        self.assertFalse(PictAIImportSettings.objects.exists())

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_proxy_check_uses_saved_credentials_while_disabled_and_remembers_successful_url(self, session_factory):
        settings = PictAIImportSettings.objects.create(
            proxy_url='http://192.0.2.10:3128', proxy_username='name@example.com',
            proxy_password_encrypted=encrypt_secret('pa:ss'), context='Контекст модели',
        )
        session = session_factory.return_value.__enter__.return_value
        response = session.get.return_value.__enter__.return_value
        response.status_code = 200
        url = 'https://check.example.com/health'
        with patch('skinali.proxy_check.perf_counter', side_effect=[2, 2.375]):
            result = self.client.post(self.settings_url, {
                'section': 'proxy_check', 'proxy_check_url': url, 'proxy_address': '192.0.2.35:8888',
            })
        self.assertEqual(result.json(), {
            'working': True, 'http_status': 200, 'elapsed_ms': 375, 'proxy_check_url': url,
        })
        self.assertFalse(session.trust_env)
        session.get.assert_called_once_with(
            url, proxies={'https': 'http://name%40example.com:pa%3Ass@192.0.2.10:3128'},
            timeout=10, allow_redirects=False, stream=True,
        )
        session.post.assert_not_called()
        settings.refresh_from_db()
        self.assertFalse(settings.proxy_enabled)
        self.assertEqual(settings.context, 'Контекст модели')
        self.assertEqual(settings.proxy_check_url, url)
        self.assertContains(self.client.get(self.settings_url), f'value="{url}"')
        result = self.client.post(self.settings_url, {'section': 'proxy_check', 'proxy_check_url': ''})
        self.assertEqual(session.get.call_args.args[0], 'https://httpbin.org/status/200')
        self.assertEqual(result.json()['proxy_check_url'], PictAIImportSettings.DEFAULT_PROXY_CHECK_URL)

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_proxy_check_requires_saved_proxy_public_https_url_permission_and_csrf(self, session_factory):
        data = {'section': 'proxy_check', 'proxy_check_url': 'https://check.example.com/'}
        self.assertEqual(self.client.post(self.settings_url, data).status_code, 400)
        self.assertFalse(PictAIImportSettings.objects.exists())
        PictAIImportSettings.objects.create(proxy_url='http://192.0.2.10:3128')
        for invalid in (
            'http://example.com/', 'https://localhost/', 'https://127.0.0.1/', 'https://[::1]/',
            'https://192.168.10.1/test', 'https://test.local/', 'https://user:pass@example.com/',
            'https://example.com/?key=secret', 'https://example.com/' + 'a' * 500,
        ):
            with self.subTest(url=invalid):
                result = self.client.post(self.settings_url, {**data, 'proxy_check_url': invalid})
                self.assertEqual(result.status_code, 400)
                self.assertIn('error', result.json())
        self.client.get(self.settings_url, data)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(self.settings_url, data).status_code, 403)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.editor)
        self.assertEqual(csrf_client.post(self.settings_url, data).status_code, 403)
        session_factory.assert_not_called()

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_proxy_check_failure_never_retries_directly_or_saves_a_failed_url(self, session_factory):
        settings = PictAIImportSettings.objects.create(proxy_url='https://192.0.2.10:8443', proxy_enabled=True)
        session = session_factory.return_value.__enter__.return_value
        data = {'section': 'proxy_check', 'proxy_check_url': 'https://check.example.com/health'}
        for failure, message in (
            (204, 'HTTP 204'), (301, 'HTTP 301'), (407, 'логин и пароль'), (503, 'HTTP 503'),
            (requests.Timeout('secret'), '10 секунд'),
            (requests.exceptions.ProxyError('Tunnel connection failed: 407 secret'), 'логин и пароль'),
            (requests.exceptions.ProxyError('secret'), 'Нет соединения с прокси'),
            (requests.exceptions.SSLError('secret'), 'сертификат'),
            (requests.ConnectionError('secret'), 'сервисом проверки'),
        ):
            with self.subTest(failure=failure):
                session.get.reset_mock()
                session.get.side_effect = failure if isinstance(failure, Exception) else None
                session.get.return_value.__enter__.return_value.status_code = failure
                result = self.client.post(self.settings_url, data).json()
                self.assertFalse(result['working'])
                self.assertIn(message, result['error'])
                self.assertNotIn('secret', str(result))
                session.get.assert_called_once()
                self.assertEqual(session.get.call_args.kwargs['proxies'], {'https': settings.proxy_url})
        session.get.side_effect = None
        session.get.return_value.__enter__.return_value.status_code = 200
        with patch('skinali.proxy_check.perf_counter', side_effect=[0, 10.1]):
            self.assertFalse(self.client.post(self.settings_url, data).json()['working'])
        settings.refresh_from_db()
        self.assertTrue(settings.proxy_enabled)
        self.assertEqual(settings.proxy_check_url, PictAIImportSettings.DEFAULT_PROXY_CHECK_URL)

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_gemini_prepares_only_enabled_values_and_keeps_number_from_filename(self, session_factory):
        model = self.model()
        PictAIImportSettings.objects.create(
            context='Пиши кратко.', proxy_url='http://proxy.example.com:3128', proxy_enabled=True,
            proxy_username='name@example.com', proxy_password_encrypted=encrypt_secret('pa:ss'),
        )
        change = self.client.get(reverse('admin:pict_pict_ai_model_change', args=[model.pk]))
        preview = json.loads(change.context['form']['request_body'].value())
        preview['generationConfig']['temperature'] = 0.4
        preview['generationConfig']['responseMimeType'] = 'text/plain'
        self.assertRedirects(self.save_request_body(model, json.dumps(preview)), self.settings_url)
        model.refresh_from_db()
        self.assertEqual(model.request_options, {'generationConfig': {'temperature': 0.4}})
        session = session_factory.return_value.__enter__.return_value
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{
            'text': '{"alt":"Розовые цветы","name":555,"photo":"other.jpg","color":["Розовый"],'
                    '"cat":["Цветы"],"tags":["цветы","сакура"],"is_published":false,"is_popular":true,'
                    '"seo_title":"Выключенное поле"}',
        }]}}]}
        response = self.generate(model)
        self.assertEqual(response.status_code, 200, response.json())
        proposal = response.json()
        self.assertNotIn('diagnostics', proposal)
        self.assertEqual(proposal['values'], {
            'name': 887, 'alt': 'Розовые цветы', 'color': [self.color.pk],
            'cat': [self.category.pk], 'tags': [self.tag.pk],
        })
        self.assertEqual(proposal['new_tags'], ['сакура'])
        self.assertTrue(proposal['tag_token'])
        self.assertFalse(TagPict.objects.filter(tag='сакура').exists())
        self.assertEqual(Pict.objects.count(), 1)
        address = session.post.call_args.args[0]
        options = session.post.call_args.kwargs
        self.assertTrue(address.endswith('/gemini-flash:generateContent'))
        self.assertFalse(session.trust_env)
        self.assertFalse(options['allow_redirects'])
        self.assertEqual(options['proxies'], {'https': 'http://name%40example.com:pa%3Ass@proxy.example.com:3128'})
        payload = options['json']
        self.assertEqual(payload['contents'][0]['parts'][0]['text'].splitlines(), [
            'Пиши кратко.', '', 'color — ["Розовый"]', 'cat — ["Цветы"]', 'tags — ["цветы"]',
        ])
        self.assertTrue(base64.b64decode(payload['contents'][0]['parts'][1]['inlineData']['data']).startswith(b'\xff\xd8'))
        self.assertEqual(payload['generationConfig']['responseMimeType'], 'application/json')
        self.assertEqual(payload['generationConfig']['temperature'], 0.4)
        self.assertEqual(payload['generationConfig']['responseJsonSchema']['properties']['alt'], {'type': 'string'})
        self.assertNotIn('is_published', payload['generationConfig']['responseJsonSchema']['properties'])

        self.client.post(self.settings_url, {'section': 'proxy_enabled'})
        self.assertEqual(self.generate(model).status_code, 200)
        self.assertIsNone(session.post.call_args.kwargs['proxies'])

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_chat_saves_and_uses_the_full_url_without_appending_a_path(self, session_factory):
        add_model = reverse('admin:pict_pict_ai_model_add')
        endpoint = 'https://api.example.com/custom/v1/analyze/'
        data = {
            'name': 'Модель', 'api_type': 'chat_completions',
            'model_id': 'vision-model', 'api_key': 'fake-api-key',
        }
        response = self.client.post(add_model, {**data, 'base_url': endpoint.removeprefix('https://')})
        self.assertContains(response, 'Укажите публичный HTTPS-адрес API')
        self.assertRedirects(self.client.post(add_model, {**data, 'base_url': endpoint}), self.settings_url)
        model = PictAIModel.objects.get()
        self.assertEqual(model.base_url, endpoint)

        session = session_factory.return_value.__enter__.return_value
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {'choices': [{'message': {'content': '{"alt":"Розовые цветы"}'}}]}
        self.assertEqual(self.generate(model, test='1').status_code, 200)
        self.assertEqual(session.post.call_args.args[0], endpoint)

        change = reverse('admin:pict_pict_ai_model_change', args=[model.pk])
        other_endpoint = 'https://other.example.com/api/chat/completions'
        self.assertRedirects(
            self.client.post(change, {**data, 'api_key': '', 'base_url': other_endpoint}), self.settings_url,
        )
        model.refresh_from_db()
        self.assertEqual(model.base_url, other_endpoint)
        self.assertEqual(decrypt_secret(model.api_key_encrypted), 'fake-api-key')
        response = self.client.post(change, {**data, 'api_type': 'gemini', 'api_key': '', 'base_url': ''})
        self.assertContains(response, 'Введите API-ключ для этого подключения.')

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_chat_test_shows_raw_and_validates_without_saving(self, session_factory):
        model = self.model(PictAIModel.API.CHAT_COMPLETIONS)
        PictAIImportSettings.objects.create(context='Публиковать только подготовленные изображения.')
        change_url = reverse('admin:pict_pict_ai_model_change', args=[model.pk])
        initial_body = json.loads(self.client.get(change_url).context['form']['request_body'].value())
        initial_body['temperature'] = 0.2
        self.assertRedirects(self.save_request_body(model, json.dumps(initial_body)), self.settings_url)
        model.refresh_from_db()
        self.assertEqual(model.request_options, {'temperature': 0.2})
        session = session_factory.return_value.__enter__.return_value
        session.post.return_value.status_code = 200
        raw = '{"alt":"Розовые цветы","is_published":false,"is_popular":true,"tags":["Новый тег"]}'
        session.post.return_value.json.return_value = {'choices': [{'message': {'content': raw}}]}
        response = self.generate(model, 'flower.jpg', test='1')
        self.assertEqual(response.status_code, 200, response.json())
        result = response.json()
        self.assertEqual(result['raw'], raw)
        self.assertEqual(result['values'], {
            'Описание': 'Розовые цветы', 'Изображение': 'flower.jpg', 'Опубликовано': False, 'Теги': [],
        })
        self.assertNotIn('tag_token', result)
        self.assertEqual(result['new_tags'], ['Новый тег'])
        self.assertFalse(TagPict.objects.filter(tag='Новый тег').exists())
        body = session.post.call_args.kwargs['json']
        self.assertEqual(session.post.call_args.args[0], model.base_url)
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        self.assertEqual(body['temperature'], 0.2)
        self.assertFalse(body['enable_thinking'])
        self.assertTrue(body['messages'][0]['content'][1]['image_url']['url'].startswith('data:image/jpeg;base64,'))

        change = self.client.get(change_url)
        self.assertContains(change, f'value="{model.base_url}"')
        preview = json.loads(change.context['form']['request_body'].value())
        self.assertEqual(preview['messages'][0]['content'][0]['text'], '<общий контекст>')
        self.assertEqual(
            preview['messages'][0]['content'][1]['image_url']['url'],
            'data:image/jpeg;base64,<изображение в Base64>',
        )
        preview['messages'] = body['messages']
        self.assertEqual(preview, body)
        self.assertEqual(session.post.call_count, 1)

        session.post.return_value.json.return_value = {'choices': [{'message': {'content': '{"alt":}'}}]}
        failed = self.generate(model, test='1')
        self.assertEqual(failed.status_code, 422)
        self.assertEqual(failed.json()['raw'], '{"alt":}')
        self.assertIn('Ошибка JSON', failed.json()['error'])

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_proxy_error_does_not_retry_directly(self, session_factory):
        model = self.model()
        PictAIImportSettings.objects.create(proxy_url='http://proxy.example.com:3128', proxy_enabled=True)
        session = session_factory.return_value.__enter__.return_value
        session.post.side_effect = requests.exceptions.ProxyError('sensitive raw error')
        response = self.generate(model)
        self.assertEqual(response.status_code, 502)
        self.assertIn('прокси', response.json()['error'])
        self.assertNotIn('sensitive raw error', response.json()['error'])
        session.post.assert_called_once()

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_regeneration_restricts_prompt_schema_and_proposal_and_keeps_local_values(self, session_factory):
        PictAIImportSettings.objects.create(context='Мои правила. is_popular')
        fields = self.client.get(self.context_url, {'fields': '1'}).json()['fields']
        self.assertEqual(list(fields), ['alt', 'is_popular', 'color', 'cat', 'tags'])
        self.assertEqual(fields['alt'], 'Описание')
        session = session_factory.return_value.__enter__.return_value
        response = session.post.return_value
        response.status_code = 200
        raw = '{"alt":"Розы","cat":["Цветы"],"color":["Розовый"],"tags":["Новый"],"name":17,"is_popular":true}'
        for api in PictAIModel.API:
            with self.subTest(api=api):
                model = self.model(api)
                response.json.return_value = {
                    'candidates': [{'content': {'parts': [{'text': raw}]}}],
                    'choices': [{'message': {'content': raw}}],
                }
                result = self.generate(model, fields=['cat', 'alt'])
                self.assertEqual(result.status_code, 200, result.json())
                self.assertEqual(result.json(), {
                    'values': {'alt': 'Розы', 'cat': [self.category.pk]}, 'errors': {}, 'new_tags': [], 'tag_token': '',
                })
                body = session.post.call_args.kwargs['json']
                if api == PictAIModel.API.GEMINI:
                    schema = body['generationConfig']['responseJsonSchema']
                    self.assertEqual(set(schema['properties']), {'cat', 'alt'})
                    prompt = body['contents'][0]['parts'][0]['text']
                else:
                    prompt = body['messages'][0]['content'][0]['text']
                self.assertIn('cat — ["Цветы"]', prompt)
                self.assertNotIn('color —', prompt)
                self.assertNotIn('tags —', prompt)
                self.assertTrue(prompt.endswith('только с ключами alt, cat.'))
        self.assertEqual(PictAIImportSettings.current().context, 'Мои правила. is_popular')
        self.assertEqual(TagPict.objects.count(), 1)

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_regeneration_rejects_unavailable_fields_before_calling_provider(self, session_factory):
        model = self.model()
        for fields in ([''], ['name'], ['photo'], ['alt', 'unknown'], ['seo_h1'], ['is_published']):
            with self.subTest(fields=fields):
                self.assertEqual(self.generate(model, fields=fields).status_code, 400)
        PictImportSettings.objects.update(enabled_fields=['name', 'photo'])
        self.assertEqual(self.client.get(self.context_url, {'fields': '1'}).json(), {'fields': {}})
        self.assertEqual(self.generate(model, fields=['alt']).status_code, 400)
        session_factory.assert_not_called()

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_gemini_diagnostics_count_only_requested_model_fields(self, session_factory):
        model = self.model()
        response = session_factory.return_value.__enter__.return_value.post.return_value
        response.status_code = 200
        raw = '{"alt":"Розы","tags":["Новый"],"cat":["Неизвестная"],"color":false}'
        payload = {
            'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': raw}]}}],
            'usageMetadata': {'promptTokenCount': 572, 'candidatesTokenCount': 84},
        }
        response.json.return_value = payload
        with patch('pict.services.admin_ai_import.perf_counter', side_effect=[10, 14.32]):
            result = self.generate(model, test='1').json()
        diagnostics = result['diagnostics']
        self.assertEqual(diagnostics['elapsed_ms'], 4320)
        self.assertEqual(diagnostics['http_status'], 200)
        self.assertEqual(diagnostics['input_tokens'], 572)
        self.assertEqual(diagnostics['output_tokens'], 84)
        self.assertEqual(diagnostics['finish_reason'], 'STOP')
        self.assertTrue(diagnostics['json_valid'])
        self.assertEqual(diagnostics['accepted_fields'], 2)
        self.assertEqual(diagnostics['requested_fields'], 4)
        self.assertEqual(len(result['values']), 4)
        self.assertEqual(json.loads(diagnostics['response_body']), payload)

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_truncated_chat_reply_includes_usage_finish_reason_and_raw_response(self, session_factory):
        model = self.model(PictAIModel.API.CHAT_COMPLETIONS)
        response = session_factory.return_value.__enter__.return_value.post.return_value
        response.status_code = 200
        raw = '{"alt":"Лимоны", "'
        payload = {
            'choices': [{'finish_reason': 'length', 'message': {'content': raw}}],
            'usage': {'prompt_tokens': 1009, 'completion_tokens': 256},
        }
        response.json.return_value = payload
        result = self.generate(model, test='1')
        self.assertEqual(result.status_code, 422)
        diagnostics = result.json()['diagnostics']
        self.assertEqual(diagnostics['http_status'], 200)
        self.assertEqual(diagnostics['input_tokens'], 1009)
        self.assertEqual(diagnostics['output_tokens'], 256)
        self.assertEqual(diagnostics['finish_reason'], 'length')
        self.assertFalse(diagnostics['json_valid'])
        self.assertEqual(diagnostics['accepted_fields'], 0)
        self.assertEqual(result.json()['raw'], raw)
        self.assertEqual(json.loads(diagnostics['response_body']), payload)
        ordinary = self.generate(model)
        self.assertEqual(set(ordinary.json()), {'error'})

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_diagnostics_preserve_http_error_and_hide_credentials_and_image(self, session_factory):
        model = self.model(PictAIModel.API.CHAT_COMPLETIONS)
        PictAIImportSettings.objects.create(
            proxy_url='http://192.0.2.10:3128', proxy_enabled=True, proxy_username='editor',
            proxy_password_encrypted=encrypt_secret('proxy:test'),
        )
        response = session_factory.return_value.__enter__.return_value.post.return_value
        response.status_code = 403
        response.json.return_value = {
            'error': {'message': 'Quota exceeded: fake-api-key proxy:test proxy%3Atest', 'code': 5035},
            'headers': {'Authorization': 'some-secret', 'x-goog-api-key': 'sensitive'},
            'extra': ['Bearer private-key', {'token': 'secret-token'}, 'data:image/jpeg;base64,ABCD'],
        }
        result = self.generate(model, test='1')
        self.assertEqual(result.status_code, 502)
        diagnostics = result.json()['diagnostics']
        self.assertEqual(diagnostics['http_status'], 403)
        self.assertNotIn('json_valid', diagnostics)
        self.assertNotIn('input_tokens', diagnostics)
        self.assertEqual(json.loads(diagnostics['response_body'])['error']['code'], 5035)
        for secret in ('fake-api-key', 'proxy:test', 'proxy%3Atest', 'some-secret', 'sensitive',
                       'private-key', 'secret-token', 'ABCD'):
            self.assertNotIn(secret, result.content.decode())

        response.status_code = 503
        response.json.side_effect = ValueError()
        response.text = 'Service unavailable for Bearer fake-api-key'
        diagnostics = self.generate(model, test='1').json()['diagnostics']
        self.assertIn('Service unavailable', diagnostics['response_body'])
        self.assertNotIn('fake-api-key', diagnostics['response_body'])

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_timeout_diagnostics_do_not_invent_response_data(self, session_factory):
        post = session_factory.return_value.__enter__.return_value.post
        post.side_effect = requests.Timeout('sensitive raw error')
        result = self.generate(self.model(), test='1')
        self.assertEqual(result.status_code, 502)
        self.assertNotIn('sensitive raw error', result.content.decode())
        diagnostics = result.json()['diagnostics']
        self.assertIn('elapsed_ms', diagnostics)
        self.assertNotIn('http_status', diagnostics)
        self.assertNotIn('response_body', diagnostics)

    @patch('pict.services.admin_ai_import.requests.Session')
    def test_masking_does_not_change_field_validation_or_expose_secrets_in_the_preview(self, session_factory):
        model = self.model()
        PictAIImportSettings.objects.create(
            proxy_url='http://192.0.2.10:3128', proxy_enabled=True, proxy_username='editor',
            proxy_password_encrypted=encrypt_secret('alt'),
        )
        response = session_factory.return_value.__enter__.return_value.post.return_value
        response.status_code = 200
        response.json.return_value = {
            'candidates': [{'content': {'parts': [
                {'text': '{"alt":"Розы fake-api-key","api_key":"other-secret"}'},
            ]}}],
            'echo': {'inlineData': {'mimeType': 'image/jpeg', 'data': 'ABC123'}},
        }
        result = self.generate(model, test='1')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['diagnostics']['accepted_fields'], 1)
        self.assertEqual(result.json()['values']['Описание'], 'Розы ***')
        for secret in ('fake-api-key', 'other-secret', 'ABC123'):
            self.assertNotIn(secret, result.content.decode())

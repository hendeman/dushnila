import base64
import json
import re
from io import BytesIO
from ipaddress import ip_address
from time import perf_counter
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import requests
from django.core.exceptions import ValidationError
from PIL import Image, ImageOps

from leads.secrets import decrypt_secret
from pict.models import PictAIModel, TagPict
from pict.services.admin_json_import import IMPORT_EXAMPLES, REFERENCE_FIELDS


LOCAL_FIELDS = frozenset({'name', 'photo'})
FLAG_RULES = {
    'is_published': re.compile(r'\bis_published\b|публикац|публиков|публику', re.IGNORECASE),
    'is_popular': re.compile(r'\bis_popular\b|популярн', re.IGNORECASE),
}
RAW_IMAGE_TYPES = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp'}
GEMINI_API_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta'


class AIImportError(Exception):
    pass


def generation_fields(context, settings):
    return [
        key for key in IMPORT_EXAMPLES
        if key in settings.enabled_fields and key not in LOCAL_FIELDS
        and (key not in FLAG_RULES or FLAG_RULES[key].search(context))
    ]


def build_context(context, settings, *, test=False, selected_fields=None):
    fields = generation_fields(context, settings)
    if selected_fields is not None:
        selected = set(selected_fields)
        if not selected or not selected.issubset(fields):
            raise ValidationError('Выберите доступные поля для повторной генерации. Откройте список заново.')
        fields = [key for key in fields if key in selected]
    if test and not fields:
        fields = ['alt']

    properties = {}
    catalog = []
    for key in fields:
        if key in FLAG_RULES:
            properties[key] = {'type': ['boolean', 'null']}
        elif key in REFERENCE_FIELDS or key == 'tags':
            model, field_name = (TagPict, 'tag') if key == 'tags' else REFERENCE_FIELDS[key]
            names = list(model.objects.order_by(field_name).values_list(field_name, flat=True).distinct())
            catalog.append(f'{key} — {json.dumps(names, ensure_ascii=False)}')
            properties[key] = {'type': 'array', 'items': {'type': 'string'}}
            if names and key in REFERENCE_FIELDS:
                properties[key]['items']['enum'] = names
        else:
            properties[key] = {'type': 'string'}

    text = [context.strip(), '\n'.join(catalog)]
    if selected_fields is not None:
        text.append('Для этого запроса верни один объект JSON только с ключами ' + ', '.join(fields) + '.')
    return '\n\n'.join(part for part in text if part), {'type': 'object', 'properties': properties}


def get_local_values(filename, settings):
    prefix = re.match(r'^([0-9]+)_', filename)
    if 'name' in settings.enabled_fields and prefix:
        return {'name': int(prefix[1])}
    return {}


def validate_chat_api_url(url):
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or '').rstrip('.').lower()
        port = parsed.port
    except ValueError as error:
        raise ValidationError('Укажите корректный HTTPS-адрес API.') from error
    try:
        public_host = ip_address(host).is_global
    except ValueError:
        public_host = '.' in host and not host.endswith(('.localhost', '.local', '.internal'))
    if (parsed.scheme != 'https' or not public_host or parsed.username is not None
            or parsed.query or parsed.fragment or port == 0):
        raise ValidationError('Укажите публичный HTTPS-адрес API без логина, пароля и параметров.')


def _read_image(upload):
    try:
        with Image.open(upload) as image:
            mime_type = RAW_IMAGE_TYPES.get(image.format)
            if mime_type and upload.size <= 10 * 1024 * 1024:
                image.verify()
                upload.seek(0)
                return mime_type, base64.b64encode(upload.read()).decode('ascii')
            # Уменьшаем копию для API, сохраняя исходный файл в форме.
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1800, 1800))
            rgba = image.convert('RGBA')
            canvas = Image.new('RGB', rgba.size, 'white')
            canvas.paste(rgba, mask=rgba.getchannel('A'))
            with BytesIO() as buffer:
                canvas.save(buffer, 'JPEG', quality=90)
                return 'image/jpeg', base64.b64encode(buffer.getbuffer()).decode('ascii')
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise AIImportError('Не удалось прочитать файл для анализа. Выберите исправное изображение.') from error


def _proxy_address(settings):
    if not settings.proxy_enabled or not settings.proxy_url:
        return ''
    if not settings.proxy_username:
        return settings.proxy_url
    proxy = urlsplit(settings.proxy_url)
    password = decrypt_secret(settings.proxy_password_encrypted)
    if not password:
        raise ValidationError('Укажите пароль HTTP/HTTPS-прокси.')
    userinfo = f'{quote(settings.proxy_username, safe="")}:{quote(password, safe="")}'
    return urlunsplit((proxy.scheme, f'{userinfo}@{proxy.netloc}', '', '', ''))


def _chat_request_defaults(url, model_id):
    try:
        host = urlsplit(url).hostname or ''
    except ValueError:
        return {}
    if model_id.casefold().startswith('qwen') and host.endswith(('.aliyuncs.com', '.alibabacloud.com')):
        return {'enable_thinking': False}
    return {}


def _request_body(model, context, schema, mime_type, image):
    if model.api_type == PictAIModel.API.GEMINI:
        return {
            **model.request_options,
            'contents': [{'parts': [
                {'text': context},
                {'inlineData': {'mimeType': mime_type, 'data': image}},
            ]}],
            'generationConfig': {
                **model.request_options.get('generationConfig', {}),
                'responseMimeType': 'application/json',
                'responseJsonSchema': schema,
            },
        }

    return {
        **_chat_request_defaults(model.base_url, model.model_id),
        **model.request_options,
        'model': model.model_id,
        'messages': [{'role': 'user', 'content': [
            {'type': 'text', 'text': context},
            {'type': 'image_url', 'image_url': {'url': f'data:{mime_type};base64,{image}'}},
        ]}],
        'response_format': {'type': 'json_object'},
    }


def gemini_api_url(model_id):
    return f'{GEMINI_API_BASE_URL}/models/{quote(model_id, safe="")}:generateContent'


def _provider_request(model, context, schema, mime_type, image, key):
    if model.api_type == PictAIModel.API.GEMINI:
        endpoint = gemini_api_url(model.model_id)
        headers = {'x-goog-api-key': key}
    else:
        endpoint = model.base_url
        validate_chat_api_url(endpoint)
        headers = {'Authorization': f'Bearer {key}'}
    return endpoint, headers, _request_body(model, context, schema, mime_type, image)


def preview_request_body(model, schema):
    return _request_body(
        model, '<общий контекст>', schema, 'image/jpeg', '<изображение в Base64>',
    )


def extract_request_options(body, model):
    if not isinstance(body, dict):
        raise ValidationError('Тело запроса должно быть одним JSON-объектом.')
    if body.get('stream', False) is not False:
        raise ValidationError('Для ИИ-импорта укажите "stream": false или удалите параметр stream.')

    generated_fields = {'model', 'messages', 'contents', 'response_format', 'generationConfig'}
    options = {key: value for key, value in body.items() if key not in generated_fields}
    if model.api_type == PictAIModel.API.CHAT_COMPLETIONS:
        defaults = _chat_request_defaults(model.base_url, model.model_id)
        if defaults.get('enable_thinking') is False and options.get('enable_thinking') is False:
            options.pop('enable_thinking')
    generation_config = body.get('generationConfig', {})
    if not isinstance(generation_config, dict):
        raise ValidationError('Параметр generationConfig должен быть JSON-объектом.')
    generation_options = {
        key: value for key, value in generation_config.items() if key not in {'responseMimeType', 'responseJsonSchema'}
    }
    if generation_options:
        options['generationConfig'] = generation_options
    return options


def _response_text(model, payload):
    try:
        if model.api_type == PictAIModel.API.GEMINI:
            parts = payload['candidates'][0]['content']['parts']
            text = ''.join(part.get('text', '') for part in parts if not part.get('thought'))
        else:
            text = payload['choices'][0]['message']['content']
    except (AttributeError, IndexError, KeyError, TypeError) as error:
        raise AIImportError('Сервис не вернул текст ответа. Проверьте выбранную модель и повторите запрос.') from error
    if not isinstance(text, str) or not text.strip():
        raise AIImportError('Сервис вернул пустой ответ. Попробуйте повторить запрос.')
    return text


_SECRET_FIELD = re.compile(
    r'^(?:[\w-]*authorization|(?:x[-_])?(?:goog[-_])?api[-_]?key|(?:access|refresh|id)?[-_]?token|'
    r'(?:proxy[-_]?)?(?:user(?:name)?|password)|(?:client[-_]?)?secret|(?:set[-_])?cookie)$', re.I,
)
_CREDENTIAL = re.compile(r'\b(Bearer|Basic)\s+[\w.+/=-]+', re.I)
_INLINE_IMAGE = re.compile(r'data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]+', re.I)
_TEXT_SECRET = re.compile(
    r'(\b(?:api[-_]?key|password|access[-_]?token|refresh[-_]?token|client[-_]?secret|token)'
    r'["\x27]?\s*[:=]\s*["\x27]?)[^"\x27\s,;&}]+', re.I,
)


class AITestDiagnostics:
    """Маскируем только копию для просмотра, чтобы тест проверял исходный ответ модели."""

    def __init__(self, requested_fields):
        self.metrics = {'requested_fields': requested_fields, 'accepted_fields': 0}
        self._secrets = ()

    def _clean(self, value):
        if isinstance(value, dict):
            result = {}
            for name, child in value.items():
                if _SECRET_FIELD.fullmatch(name):
                    child = '***'
                elif name == 'data' and str(value.get('mimeType', value.get('mime_type', ''))).startswith('image/'):
                    child = '<изображение в Base64>'
                else:
                    child = self._clean(child)
                result[name if name not in self._secrets else '***'] = child
            return result
        if isinstance(value, list):
            return [self._clean(item) for item in value]
        if isinstance(value, str):
            value = _INLINE_IMAGE.sub('<изображение в Base64>', value)
            for secret in self._secrets:
                value = value.replace(secret, '***')
            value = _CREDENTIAL.sub(r'\1 ***', value)
            return _TEXT_SECRET.sub(r'\1***', value)
        return value

    def record(self, model, response, payload, key, proxy):
        # Сервис может вернуть реквизиты в теле ошибки. Заголовки запроса не передаём.
        credentials = urlsplit(proxy)
        secrets = {key, proxy, credentials.username, credentials.password}
        secrets.update(unquote(item) for item in tuple(secrets) if item)
        self._secrets = sorted(filter(None, secrets), key=len, reverse=True)
        self.metrics['http_status'] = response.status_code
        if payload is None:
            self.metrics['response_body'] = self._clean(response.text)
            return
        try:
            self.metrics['response_body'] = json.dumps(self._clean(payload), ensure_ascii=False, indent=2)
        except RecursionError:
            self.metrics['response_body'] = 'Слишком много уровней вложенности для просмотра.'
        if not isinstance(payload, dict):
            return
        gemini = model.api_type == PictAIModel.API.GEMINI
        usage = payload.get('usageMetadata' if gemini else 'usage')
        if isinstance(usage, dict):
            counts = {
                'input_tokens': usage.get('promptTokenCount' if gemini else 'prompt_tokens'),
                'output_tokens': usage.get('candidatesTokenCount' if gemini else 'completion_tokens'),
            }
            self.metrics.update((key, value) for key, value in counts.items() if type(value) is int and value >= 0)
        choices = payload.get('candidates' if gemini else 'choices')
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            reason = choices[0].get('finishReason' if gemini else 'finish_reason')
            if isinstance(reason, str):
                self.metrics['finish_reason'] = self._clean(reason)

    def result(self, raw, **fields):
        result = {key: self._clean(value) for key, value in fields.items()}
        if raw:
            result['raw'] = self._clean(raw)
        result['diagnostics'] = self.metrics
        return result


def generate_text(model, settings, context, schema, upload, *, diagnostics=None):
    mime_type, image = _read_image(upload)
    key = decrypt_secret(model.api_key_encrypted)
    if not key:
        raise ValidationError('Для выбранной модели не задан API-ключ.')
    address, headers, body = _provider_request(model, context, schema, mime_type, image, key)
    proxy = _proxy_address(settings)
    started = perf_counter()
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(
                address, json=body, headers=headers,
                proxies={'https': proxy} if proxy else None,
                timeout=(8, 60), allow_redirects=False,
            )
    except requests.exceptions.ProxyError as error:
        raise AIImportError('Не удалось подключиться через прокси. Проверьте адрес и учётные данные.') from error
    except requests.Timeout as error:
        raise AIImportError('Сервис не ответил вовремя. Повторите запрос.') from error
    except requests.RequestException as error:
        raise AIImportError('Не удалось связаться с API. Проверьте адрес подключения и прокси.') from error
    finally:
        if diagnostics is not None:
            diagnostics.metrics['elapsed_ms'] = round((perf_counter() - started) * 1000)

    try:
        payload = response.json()
    except (ValueError, RecursionError):
        payload = None
    if diagnostics is not None:
        diagnostics.record(model, response, payload, key, proxy)

    if response.status_code in {401, 403}:
        raise AIImportError(f'API отклонил запрос (HTTP {response.status_code}). Проверьте ключ и доступ к модели.')
    if response.status_code == 407:
        raise AIImportError('Прокси отклонил авторизацию. Проверьте логин и пароль.')
    if response.status_code == 429:
        raise AIImportError('Сервис ограничил число запросов или исчерпана квота (HTTP 429).')
    if not 200 <= response.status_code < 300:
        raise AIImportError(f'API отклонил запрос (HTTP {response.status_code}). Проверьте модель и адрес API.')
    if payload is None:
        raise AIImportError('Сервис вернул ответ в неподдерживаемом формате.')
    return _response_text(model, payload)

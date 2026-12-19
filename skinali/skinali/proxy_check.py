from ipaddress import ip_address
from time import perf_counter
from urllib.parse import urlsplit

import requests
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.views.decorators.debug import sensitive_variables


DEFAULT_PROXY_CHECK_URL = 'https://httpbin.org/status/200'
PROXY_CHECK_MAX_LENGTH = 500
PROXY_CHECK_TIMEOUT = 10


class ProxyCheckError(Exception):
    pass


def validate_public_https_url(url, label):
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or '').rstrip('.').lower()
        port = parsed.port
    except ValueError as error:
        raise ValidationError(f'Укажите корректный HTTPS-адрес {label}.') from error
    try:
        address = ip_address(host)
        public_host = address.is_global and not address.is_multicast
    except ValueError:
        public_host = '.' in host and not host.endswith(('.localhost', '.local', '.internal'))
    if (parsed.scheme != 'https' or not public_host or parsed.username is not None
            or parsed.query or parsed.fragment or port == 0):
        raise ValidationError(f'Укажите публичный HTTPS-адрес {label} без логина, пароля и параметров.')


@sensitive_variables('proxy')
def check_proxy(proxy, url):
    """Проверяет HTTPS-запрос через переданный прокси."""
    if not proxy:
        raise ValidationError('Сначала добавьте прокси.')
    validate_public_https_url(url, 'для проверки')
    if len(url) > PROXY_CHECK_MAX_LENGTH:
        raise ValidationError('Слишком длинный URL для проверки.')
    URLValidator(schemes=['https'], message='Укажите корректный HTTPS-адрес для проверки.')(url)

    timeout_message = f'Нет ответа за {PROXY_CHECK_TIMEOUT} секунд.'
    auth_message = 'Прокси отклонил авторизацию (HTTP 407). Проверьте логин и пароль.'
    started = perf_counter()
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                url, proxies={'https': proxy}, timeout=PROXY_CHECK_TIMEOUT,
                allow_redirects=False, stream=True,
            ) as response:
                status = response.status_code
    except requests.Timeout as error:
        raise ProxyCheckError(timeout_message) from error
    except requests.exceptions.ProxyError as error:
        # При создании HTTPS-туннеля код 407 приходит внутри исключения.
        if 'Tunnel connection failed: 407' in str(error):
            raise ProxyCheckError(auth_message) from error
        raise ProxyCheckError('Нет соединения с прокси. Проверьте адрес, порт и данные для входа.') from error
    except requests.exceptions.SSLError as error:
        raise ProxyCheckError('Не удалось установить защищённое соединение. Проверьте сертификат сервиса.') from error
    except requests.RequestException as error:
        raise ProxyCheckError('Не удалось связаться с сервисом проверки через прокси.') from error
    elapsed = perf_counter() - started
    if elapsed > PROXY_CHECK_TIMEOUT:
        raise ProxyCheckError(timeout_message)
    if status == 407:
        raise ProxyCheckError(auth_message)
    if status != 200:
        raise ProxyCheckError(f'Сервис проверки вернул HTTP {status}. Ожидался HTTP 200.')
    return {'http_status': status, 'elapsed_ms': round(elapsed * 1000)}

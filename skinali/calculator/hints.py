import re
from html import unescape

from django.core.exceptions import ValidationError
from django.template.defaultfilters import linebreaksbr
from django.utils.html import strip_tags
from django.utils.safestring import mark_safe

from sitecontent.rich_text import sanitize_editor_html


MAX_HINT_TEXT_LENGTH = 2000
MAX_HINT_HTML_LENGTH = 200_000


def hint_text(value):
    return unescape(strip_tags(value)).strip()


def hint_preview(value):
    # В обычном текстовом поле сохраняем границы строк и абзацев редактора.
    return hint_text(re.sub(r'<br>|</(?:p|h[2-4]|li|blockquote)>', '\n', value))


def sanitize_hint_html(value):
    if not value or len(value) > MAX_HINT_HTML_LENGTH:
        return ''
    cleaned = sanitize_editor_html(value).strip()
    if '<' not in cleaned:
        cleaned = linebreaksbr(cleaned, autoescape=False)
    return cleaned if hint_text(cleaned) else ''


def clean_hint_html(value):
    value = value or ''
    if len(value) > MAX_HINT_HTML_LENGTH:
        raise ValidationError('Оформление подсказки слишком большое.')
    cleaned = sanitize_hint_html(value)
    if len(cleaned) > MAX_HINT_HTML_LENGTH:
        raise ValidationError('Оформление подсказки слишком большое.')
    if len(hint_text(cleaned)) > MAX_HINT_TEXT_LENGTH:
        raise ValidationError(f'Текст подсказки должен содержать не более {MAX_HINT_TEXT_LENGTH} символов.')
    return cleaned


def public_hint_html(value):
    return mark_safe(sanitize_hint_html(value))

from itertools import count

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import CharField, TextField

from pict.models import Category, Color, Pict, TagAlias, TagPict, transliterate_filename_part
from pict.search import normalize_search_value


IMPORT_EXAMPLES = {
    'name': 901,
    'is_published': True,
    'alt': 'Ветка сакуры на светлом фоне',
    'photo': 'sakura.jpg',
    'is_popular': False,
    'color': ['Розовый', 'Белый'],
    'cat': ['Цветы'],
    'tags': ['сакура', 'цветы'],
    'page_description': 'Розовые цветы сакуры на светлом фоне.',
    'seo_h1': 'Скинали с цветущей веткой сакуры',
    'seo_title': 'Ветка сакуры на светлом фоне — изображение для скинали',
    'seo_description': 'Изображение ветки сакуры для печати на кухонном фартуке.',
}
IMPORT_LABELS = {
    key: str(Pict._meta.get_field(key).verbose_name) for key in IMPORT_EXAMPLES
}
REFERENCE_FIELDS = {'color': (Color, 'color'), 'cat': (Category, 'cat')}


def _resolve_reference_names(field, names):
    model, name_field = REFERENCE_FIELDS[field]
    matches = {}
    for pk, value in model.objects.values_list('pk', name_field).iterator():
        key = value.strip().casefold()
        if key in names:
            matches[key] = None if key in matches else pk
    return list(dict.fromkeys(pk for key in names if (pk := matches.get(key)) is not None))


def _resolve_tags(keys):
    tags = TagPict.objects.in_bulk(keys, field_name='normalized_tag')
    matches = {key: tag.pk for key, tag in tags.items()}
    aliases = TagAlias.objects.in_bulk(set(keys) - matches.keys(), field_name='normalized_alias')
    matches.update((key, alias.tag_id) for key, alias in aliases.items())
    return matches


def _reference_names(values, normalize, max_length, *, normalized_tag_limit=None):
    names = {}
    has_invalid_value = False
    for value in values:
        if not isinstance(value, str) or not _is_valid_text(value):
            has_invalid_value = True
            continue
        value = value.strip()
        if not value:
            continue
        key = normalize(value)
        if len(value) > max_length or (
            normalized_tag_limit is not None
            and (len(key) > normalized_tag_limit or not any(character.isalnum() for character in key))
        ):
            has_invalid_value = True
            continue
        names.setdefault(key, value)
    return names, has_invalid_value


def _is_valid_text(value):
    return '\x00' not in value and not any('\ud800' <= character <= '\udfff' for character in value)


def _clean_scalar(key, value):
    if isinstance(value, str) and not _is_valid_text(value):
        raise ValidationError('Текст содержит недопустимые символы.')
    if key == 'photo':
        if not isinstance(value, str) or value in {'.', '..'} or any(
            character in '/\\:\x00\r\n' for character in value
        ):
            raise ValidationError('Укажите имя файла с расширением, без пути к папке.')
        if not value.rpartition('.')[0] or not value.rpartition('.')[2]:
            raise ValidationError('Укажите имя файла с расширением.')
        return value

    field = Pict._meta.get_field(key)
    if key == 'name':
        if type(value) is not int:
            raise ValidationError('Укажите целое число.')
        field.run_validators(value)
        if Pict.objects.filter(name=value).exists():
            raise ValidationError('Изображение с таким номером уже существует.')
        return value
    if isinstance(field, (CharField, TextField)):
        if not isinstance(value, str):
            raise ValidationError('Укажите текст.')
        if isinstance(field, CharField) and ('\n' in value or '\r' in value):
            raise ValidationError('Укажите текст в одну строку.')
        return field.formfield().clean(value)
    if not isinstance(value, bool):
        raise ValidationError('Укажите true или false.')
    return value


def prepare_import(data, settings):
    values, errors = {}, {}
    new_tags = []
    for key in IMPORT_EXAMPLES:
        if key not in settings.enabled_fields or key not in data:
            continue
        value = data[key]
        if value is None or value == [] or isinstance(value, str) and not value.strip():
            continue
        if key not in (*REFERENCE_FIELDS, 'tags'):
            try:
                # Имя файла сравнивается с именем на диске без изменения пробелов.
                values[key] = _clean_scalar(key, value)
            except ValidationError as error:
                errors[key] = ' '.join(error.messages)
            continue

        if not isinstance(value, list):
            errors[key] = 'Укажите массив названий.'
            continue
        if key == 'tags':
            names, invalid = _reference_names(
                value, normalize_search_value, TagPict._meta.get_field('tag').max_length,
                normalized_tag_limit=TagPict._meta.get_field('normalized_tag').max_length,
            )
            matches = _resolve_tags(names)
            ids = list(dict.fromkeys(matches[name] for name in names if name in matches))
            if settings.allows_new_tags:
                new_tags = [name for normalized, name in names.items() if normalized not in matches]
        else:
            model, name_field = REFERENCE_FIELDS[key]
            names, invalid = _reference_names(value, str.casefold, model._meta.get_field(name_field).max_length)
            ids = _resolve_reference_names(key, names)
        if invalid:
            errors[key] = 'Пропущены значения, которые не являются допустимыми названиями.'
        if ids or key == 'tags' and new_tags:
            values[key] = ids
    return values, errors, new_tags


def get_or_create_import_tag(name):
    key = normalize_search_value(name)
    base_slug = transliterate_filename_part(name) or 'tag'
    max_length = TagPict._meta.get_field('slug').max_length
    for attempt in count(1):
        match = _resolve_tags([key]).get(key)
        if match is not None:
            return match
        suffix = '' if attempt == 1 else f'-{attempt}'
        slug = f'{base_slug[:max_length - len(suffix)].rstrip("-")}{suffix}'
        if TagPict.objects.filter(slug=slug).exists():
            continue
        try:
            with transaction.atomic():
                return TagPict.objects.create(tag=name, slug=slug).pk
        except (IntegrityError, ValidationError):
            # Между предварительной проверкой и INSERT тег мог появиться в другой форме.
            match = _resolve_tags([key]).get(key)
            if match is not None:
                return match
            if not TagPict.objects.filter(slug=slug).exists():
                raise

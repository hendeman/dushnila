import json

from django import forms
from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied, RequestDataTooBig
from django.http import HttpResponseNotAllowed, JsonResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse

from pict.models import PictImportSettings
from pict.services.admin_json_import import (
    IMPORT_EXAMPLES,
    IMPORT_LABELS,
    get_or_create_import_tag,
    prepare_import,
)


JSON_SYNTAX_MESSAGES = {
    'Expecting value': 'Ожидалось значение.',
    'Expecting property name enclosed in double quotes': 'Ожидался ключ в двойных кавычках.',
    "Expecting ':' delimiter": 'Ожидалось двоеточие после ключа.',
    "Expecting ',' delimiter": 'Ожидалась запятая между значениями.',
    'Unterminated string starting at': 'Строка не закрыта двойной кавычкой.',
    'Invalid control character at': 'В строке есть неэкранированный управляющий символ.',
    r'Invalid \escape': 'Некорректная последовательность после обратной косой черты.',
    r'Invalid \uXXXX escape': 'После последовательности \\u нужны четыре шестнадцатеричные цифры.',
    'Extra data': 'После JSON найдены лишние данные.',
}


def describe_json_error(error):
    line, column = error.lineno, error.colno
    detail = JSON_SYNTAX_MESSAGES.get(error.msg, error.msg)
    preceding_text = error.doc[:error.pos].rstrip(' \t\r\n')
    if preceding_text.endswith(',') and error.doc[error.pos:error.pos + 1] in (']', '}'):
        comma = len(preceding_text) - 1
        line = error.doc.count('\n', 0, comma) + 1
        column = comma - error.doc.rfind('\n', 0, comma)
        detail = 'Удалите запятую после последнего элемента.'
    return f'Ошибка JSON, строка {line}, столбец {column}. {detail}'


class PictImportSettingsForm(forms.Form):
    enabled_fields = forms.MultipleChoiceField(
        label='Поля для импорта',
        choices=tuple(IMPORT_LABELS.items()),
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    create_missing_tags = forms.BooleanField(
        label='Создавать отсутствующие теги при сохранении изображения',
        required=False,
    )


class PictJsonImportAdminMixin:
    change_list_template = 'admin/pict/pict/change_list.html'
    add_form_template = 'admin/pict/pict/add_form.html'

    def get_urls(self):
        return [
            path(
                'import-settings/',
                self.admin_site.admin_view(self.import_settings_view),
                name='pict_pict_import_settings',
            ),
            path(
                'prepare-import/',
                self.admin_site.admin_view(self.prepare_import_view),
                name='pict_pict_prepare_import',
            ),
        ] + super().get_urls()

    def import_settings_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        if request.method not in {'GET', 'POST'}:
            return HttpResponseNotAllowed(['GET', 'POST'])
        settings = PictImportSettings.current()
        form = PictImportSettingsForm(
            request.POST if request.method == 'POST' else None,
            initial={
                'enabled_fields': settings.enabled_fields,
                'create_missing_tags': settings.create_missing_tags,
            },
        )
        if request.method == 'POST' and form.is_valid():
            fields = form.cleaned_data['enabled_fields']
            PictImportSettings.objects.update_or_create(
                pk=PictImportSettings.CODE,
                defaults={
                    'enabled_fields': fields,
                    'create_missing_tags': 'tags' in fields and form.cleaned_data['create_missing_tags'],
                },
            )
            self.message_user(request, 'Настройки импорта сохранены.', messages.SUCCESS)
            return redirect(reverse('admin:pict_pict_import_settings', current_app=self.admin_site.name))
        request.current_app = self.admin_site.name
        return TemplateResponse(request, 'admin/pict/pict/import_settings.html', {
            **self.admin_site.each_context(request),
            'title': 'Настройки импорта JSON',
            'opts': self.model._meta,
            'form': form,
            'import_examples': IMPORT_EXAMPLES,
        })

    def prepare_import_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        try:
            source = request.body.decode('utf-8-sig')
        except RequestDataTooBig:
            return JsonResponse({'error': 'Файл JSON слишком большой.'}, status=413)
        except UnicodeDecodeError:
            return JsonResponse({'error': 'Не удалось прочитать файл. Сохраните его в кодировке UTF-8.'}, status=400)
        try:
            data = json.loads(source)
        except json.JSONDecodeError as error:
            return JsonResponse({'error': describe_json_error(error)}, status=400)
        except RecursionError:
            return JsonResponse({'error': 'Слишком много уровней вложенности в JSON.'}, status=400)
        except ValueError:
            return JsonResponse({'error': 'В JSON слишком большое целое число.'}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({'error': 'Файл должен содержать объект JSON с полями изображения.'}, status=400)
        return JsonResponse(self.build_import_proposal(request, data, PictImportSettings.current()))

    def build_import_proposal(self, request, data, settings):
        values, errors, new_tags = prepare_import(data, settings)
        return {
            'values': values,
            'errors': errors,
            'new_tags': new_tags,
            'tag_token': signing.dumps(new_tags, salt=self._import_tag_salt(request)) if new_tags else '',
        }

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if add:
            settings = PictImportSettings.current()
            token = request.POST.get('_import_tag_token', '')
            tags = self._get_import_tags(request, token)
            photo = request.POST.get('_import_photo_name', '') if 'photo' in settings.enabled_fields else ''
            context['pict_import'] = {
                'enabled': bool(settings.enabled_fields),
                'photo_enabled': 'photo' in settings.enabled_fields,
                'labels': IMPORT_LABELS,
                'tag_token': token,
                'new_tags': tags,
                'selected_tags': json.dumps(tags, ensure_ascii=False),
                'photo': photo if 'photo' not in context['adminform'].form.errors else '',
                'series_scope': f'{self.admin_site.name}:{request.user.pk}',
            }
        return super().render_change_form(request, context, add, change, form_url, obj)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if change:
            return
        names = self._get_import_tags(request, request.POST.get('_import_tag_token', ''))
        if names and not PictImportSettings.current().allows_new_tags:
            self.message_user(
                request, 'Новые теги пропущены: их создание отключено в настройках импорта.', messages.WARNING,
            )
        elif names:
            # Django Admin сохраняет карточку и связанные поля в одной транзакции.
            form.instance.tags.add(*(get_or_create_import_tag(name) for name in names))

    def _import_tag_salt(self, request):
        return f'pict.admin-json-import:{self.admin_site.name}:{request.user.pk}'

    def _get_import_tags(self, request, token):
        if not token:
            return []
        try:
            names = signing.loads(token, salt=self._import_tag_salt(request))
        except signing.BadSignature:
            return []
        if '_import_selected_tags' not in request.POST:
            return names
        try:
            selected = json.loads(request.POST['_import_selected_tags'])
        except (ValueError, RecursionError):
            return []
        if not isinstance(selected, list) or not all(isinstance(name, str) for name in selected):
            return []
        # Форма может только сократить подписанный список, сохраняя исходные названия.
        selected = set(selected)
        return [name for name in names if name in selected]

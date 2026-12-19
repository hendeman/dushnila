import json
import re
from ipaddress import ip_address
from urllib.parse import urlsplit

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables

from leads.secrets import decrypt_secret, encrypt_secret
from pict.admin_json_import import PictJsonImportAdminMixin, describe_json_error
from pict.models import PictAIImportSettings, PictAIModel, PictImportSettings
from pict.services.admin_ai_import import (
    AIImportError,
    AITestDiagnostics,
    build_context,
    extract_request_options,
    gemini_api_url,
    generate_text,
    get_proxy_address,
    generation_fields,
    get_local_values,
    preview_request_body,
    validate_chat_api_url,
)
from pict.services.admin_json_import import IMPORT_LABELS
from skinali.proxy_check import PROXY_CHECK_TIMEOUT, ProxyCheckError, check_proxy


def _selected_ai_model_id(models, saved_id):
    if any(model.pk == saved_id for model in models):
        return saved_id
    return models[0].pk if models else None


class AIContextForm(forms.Form):
    context = forms.CharField(label='Общий контекст', required=False, widget=forms.Textarea(attrs={'rows': 7}))


class AIProxyForm(forms.Form):
    proxy_address = forms.CharField(
        label='Адрес прокси', max_length=500,
        help_text='Укажите IP-адрес и порт, например 192.0.2.10:3128.',
    )
    proxy_username = forms.CharField(label='Логин', max_length=255, required=False)
    proxy_password = forms.CharField(
        label='Пароль', required=False, strip=False, widget=forms.PasswordInput,
        help_text='Пустое поле сохраняет пароль для прежнего адреса и логина.',
    )

    def __init__(self, *args, settings, **kwargs):
        self.settings = settings
        self.saved_address = urlsplit(settings.proxy_url).netloc
        super().__init__(*args, initial={
            'proxy_address': self.saved_address, 'proxy_username': settings.proxy_username,
        }, **kwargs)
        if self.saved_address:
            self.fields['proxy_address'].required = False
            self.fields['proxy_address'].help_text += ' Очистите поле, чтобы удалить сохранённый прокси.'

    def clean_proxy_address(self):
        address = self.cleaned_data['proxy_address']
        if not address:
            return ''
        if address == self.saved_address:
            return self.settings.proxy_url
        match = re.fullmatch(r'([0-9.]+|\[[0-9A-Fa-f:.]+\]):([0-9]{1,5})', address)
        try:
            if not match:
                raise ValueError
            host = ip_address(match[1].strip('[]'))
            port = int(match[2])
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError as error:
            raise ValidationError('Укажите IP-адрес и порт в формате IP:порт, без HTTP/HTTPS.') from error
        formatted_host = f'[{host}]' if host.version == 6 else str(host)
        return f'http://{formatted_host}:{port}'

    def clean(self):
        data = super().clean()
        if 'proxy_address' not in data:
            return data
        url = data['proxy_address']
        username = data.get('proxy_username', '') if url else ''
        data['proxy_username'] = username
        old_password = ''
        if url == self.settings.proxy_url and username == self.settings.proxy_username:
            old_password = self.settings.proxy_password_encrypted
        if username:
            try:
                password = encrypt_secret(data.get('proxy_password', '')) or old_password
                if not password:
                    raise ValidationError('Укажите пароль для этого подключения.')
            except ValidationError as error:
                self.add_error('proxy_password', error)
                return data
            data['proxy_password_encrypted'] = password
        else:
            data['proxy_password_encrypted'] = ''
        return data


class AIModelForm(forms.ModelForm):
    base_url = forms.CharField(
        label='Полный URL API', required=False, widget=forms.URLInput,
        max_length=PictAIModel._meta.get_field('base_url').max_length,
        help_text='Для Chat Completions укажите полный адрес запроса, например '
                  'https://api.deepseek.com/chat/completions. Для Gemini адрес задан сайтом.',
    )
    api_key = forms.CharField(
        label='API-ключ', required=False,
        widget=forms.TextInput(attrs={'autocomplete': 'off', 'spellcheck': 'false', 'autocapitalize': 'none'}),
        help_text='При смене типа API укажите ключ для нового подключения.',
    )
    request_body = forms.CharField(
        label='Тело запроса (JSON)', required=False,
        template_name='admin/pict/pict/ai_import_request_body.html',
        widget=forms.Textarea(attrs={'rows': 18, 'spellcheck': 'false', 'aria-label': 'Тело запроса (JSON)'}),
        help_text='Добавляйте параметры модели. Контекст, фото, идентификатор модели и формат ответа '
                  'подставляются при отправке.',
    )

    class Meta:
        model = PictAIModel
        fields = ['name', 'api_type', 'model_id', 'base_url', 'api_key', 'request_body']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.api_type == PictAIModel.API.GEMINI:
            self.fields['base_url'].widget.attrs['placeholder'] = gemini_api_url(self.instance.model_id)
        if not self.is_bound and self.instance.api_key_encrypted:
            try:
                self.initial['api_key'] = decrypt_secret(self.instance.api_key_encrypted)
            except ValidationError as error:
                self.fields['api_key'].help_text = error.messages[0]

    @sensitive_variables('text', 'body')
    def clean_request_body(self):
        text = self.cleaned_data['request_body']
        if not text:
            return text
        try:
            body = json.loads(text)
            json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
        except json.JSONDecodeError as error:
            raise ValidationError(describe_json_error(error)) from error
        except (ValueError, RecursionError) as error:
            raise ValidationError('Тело запроса содержит значение, недопустимое в JSON.') from error
        self.instance.request_options = extract_request_options(body, self.instance)
        return text

    @sensitive_variables('data', 'key')
    def clean(self):
        data = super().clean()
        api = data.get('api_type')
        model_id = data.get('model_id', '')
        if api == PictAIModel.API.GEMINI:
            model_id = model_id.removeprefix('models/')
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', model_id):
                self.add_error('model_id', 'Укажите идентификатор модели Gemini.')
            data['model_id'] = model_id
            data['base_url'] = ''
        elif api == PictAIModel.API.CHAT_COMPLETIONS and 'base_url' in data:
            try:
                validate_chat_api_url(data['base_url'])
            except ValidationError as error:
                self.add_error('base_url', error)

        key = data.get('api_key', '')
        api_changed = api != self.instance.api_type
        if key:
            try:
                if not re.fullmatch(r'[!-~]+', key):
                    raise ValidationError('Введите API-ключ без пробелов и переносов строки.')
                self.instance.api_key_encrypted = encrypt_secret(key)
            except ValidationError as error:
                self.add_error('api_key', error)
        elif not self.instance.api_key_encrypted or (api_changed and not self.errors):
            self.add_error('api_key', 'Введите API-ключ для этого подключения.')
        return data


class AIGenerationForm(forms.Form):
    model = forms.ModelChoiceField(label='Модель', queryset=PictAIModel.objects.all())
    image = forms.FileField(label='Изображение')


class PictAIImportAdminMixin(PictJsonImportAdminMixin):
    def get_urls(self):
        routes = (
            ('ai-import/', self.ai_settings_view, 'ai_import'),
            ('ai-import/model/add/', self.ai_model_view, 'ai_model_add'),
            ('ai-import/model/<int:model_id>/change/', self.ai_model_view, 'ai_model_change'),
            ('ai-import/model/<int:model_id>/delete/', self.ai_model_delete_view, 'ai_model_delete'),
            ('ai-import/context/', self.ai_context_view, 'ai_context'),
            ('ai-import/generate/', self.ai_generate_view, 'ai_generate'),
        )
        return [
            path(route, self.admin_site.admin_view(view), name=f'pict_pict_{name}')
            for route, view, name in routes
        ] + super().get_urls()

    def _ai_settings_url(self):
        return reverse('admin:pict_pict_ai_import', current_app=self.admin_site.name)

    def _ai_page(self, request, template, title, **values):
        request.current_app = self.admin_site.name
        return TemplateResponse(request, f'admin/pict/pict/{template}.html', {
            **self.admin_site.each_context(request),
            'title': title,
            'ai_settings_url': self._ai_settings_url(),
            **values,
        })

    def _check_ai_permission(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied

    @method_decorator(sensitive_post_parameters('proxy_password'))
    def ai_settings_view(self, request):
        self._check_ai_permission(request)
        if request.method not in {'GET', 'POST'}:
            return HttpResponseNotAllowed(['GET', 'POST'])
        settings = PictAIImportSettings.current()
        section = request.POST.get('section') if request.method == 'POST' else None
        if section == 'default_model':
            field = forms.ModelChoiceField(queryset=PictAIModel.objects.all())
            try:
                default_model = field.clean(request.POST.get('default_model'))
            except ValidationError:
                return JsonResponse({'error': 'Выберите модель из списка.'}, status=400)
            PictAIImportSettings.objects.update_or_create(pk=settings.pk, defaults={'default_model': default_model})
            return JsonResponse({'default_model_id': default_model.pk})
        if section == 'proxy_check':
            url = request.POST.get('proxy_check_url', '').strip() or settings.DEFAULT_PROXY_CHECK_URL
            try:
                result = check_proxy(get_proxy_address(settings), url)
            except ValidationError as error:
                return JsonResponse({'error': error.messages[0]}, status=400)
            except ProxyCheckError as error:
                return JsonResponse({'working': False, 'error': str(error)})
            if settings.proxy_check_url != url:
                PictAIImportSettings.objects.filter(pk=settings.pk).update(proxy_check_url=url)
            return JsonResponse({'working': True, 'proxy_check_url': url, **result})
        if section == 'proxy_enabled':
            enabled = request.POST.get('proxy_enabled') == '1'
            configured = PictAIImportSettings.objects.filter(pk=settings.pk).exclude(proxy_url='')
            updated = configured.update(proxy_enabled=enabled)
            if enabled and not updated:
                return JsonResponse({'error': 'Сначала добавьте прокси.'}, status=400)
            return JsonResponse({'proxy_enabled': enabled})
        if request.method == 'POST' and section not in {'context', 'proxy'}:
            return HttpResponseBadRequest()
        context_form = AIContextForm(
            request.POST if section == 'context' else None, initial={'context': settings.context},
        )
        proxy_form = AIProxyForm(request.POST if section == 'proxy' else None, settings=settings)
        if section == 'context' and context_form.is_valid():
            PictAIImportSettings.objects.update_or_create(pk=settings.pk, defaults=context_form.cleaned_data)
            self.message_user(request, 'Общий контекст сохранён.', messages.SUCCESS)
            return redirect(self._ai_settings_url())
        if section == 'proxy' and proxy_form.is_valid():
            data = proxy_form.cleaned_data
            values = {
                'proxy_url': data['proxy_address'],
                'proxy_username': data['proxy_username'],
                'proxy_password_encrypted': data['proxy_password_encrypted'],
            }
            if not values['proxy_url']:
                values['proxy_enabled'] = False
            PictAIImportSettings.objects.update_or_create(pk=settings.pk, defaults=values)
            self.message_user(request, 'Настройки прокси сохранены.', messages.SUCCESS)
            return redirect(self._ai_settings_url())
        ai_models = list(PictAIModel.objects.only('name', 'api_type', 'model_id'))
        return self._ai_page(
            request, 'ai_import_settings', 'Настройка ИИ импорта',
            context_form=context_form, proxy_form=proxy_form,
            proxy_enabled=settings.proxy_enabled, proxy_address=proxy_form.saved_address,
            proxy_check_url=settings.proxy_check_url, proxy_check_default=settings.DEFAULT_PROXY_CHECK_URL,
            proxy_check_timeout=PROXY_CHECK_TIMEOUT,
            default_model_id=_selected_ai_model_id(ai_models, settings.default_model_id),
            ai_models=ai_models,
        )

    @method_decorator(sensitive_post_parameters('api_key', 'request_body'))
    def ai_model_view(self, request, model_id=None):
        self._check_ai_permission(request)
        if request.method not in {'GET', 'POST'}:
            return HttpResponseNotAllowed(['GET', 'POST'])
        model = get_object_or_404(PictAIModel, pk=model_id) if model_id is not None else None
        form = AIModelForm(request.POST if request.method == 'POST' else None, instance=model)
        if request.method == 'POST' and form.is_valid():
            form.save()
            self.message_user(request, 'Модель сохранена.', messages.SUCCESS)
            return redirect(self._ai_settings_url())
        title = 'Изменить модель' if model else 'Добавить модель'
        _, schema = build_context(PictAIImportSettings.current().context, PictImportSettings.current(), test=True)
        body_templates = {
            api: preview_request_body(PictAIModel(api_type=api, model_id='<идентификатор модели>'), schema)
            for api in PictAIModel.API
        }
        if not form.is_bound:
            body = preview_request_body(model, schema) if model else body_templates[form.instance.api_type]
            form.initial['request_body'] = json.dumps(body, ensure_ascii=False, indent=2)
        return self._ai_page(request, 'ai_import_model', title, form=form, body_templates=body_templates)

    def ai_model_delete_view(self, request, model_id):
        self._check_ai_permission(request)
        if request.method not in {'GET', 'POST'}:
            return HttpResponseNotAllowed(['GET', 'POST'])
        model = get_object_or_404(PictAIModel, pk=model_id)
        if request.method == 'POST':
            model.delete()
            self.message_user(request, 'Модель удалена.', messages.SUCCESS)
            return redirect(self._ai_settings_url())
        return self._ai_page(request, 'ai_import_delete', 'Удалить модель', ai_model=model)

    def ai_context_view(self, request):
        self._check_ai_permission(request)
        if request.method == 'GET':
            context = PictAIImportSettings.current().context
            if request.GET.get('fields') == '1':
                fields = generation_fields(context, PictImportSettings.current())
                return JsonResponse({'fields': {key: IMPORT_LABELS[key] for key in fields}})
            return JsonResponse({'context': context})
        if request.method != 'POST':
            return HttpResponseNotAllowed(['GET', 'POST'])
        form = AIContextForm(request.POST)
        if not form.is_valid():
            return JsonResponse({'error': 'Проверьте общий контекст.'}, status=400)
        context = form.cleaned_data['context']
        if request.POST.get('action') == 'preview':
            prompt, _ = build_context(context, PictImportSettings.current())
            return JsonResponse({'context': prompt})
        PictAIImportSettings.objects.update_or_create(
            pk=PictAIImportSettings.CODE, defaults={'context': context},
        )
        return JsonResponse({'context': context})

    def ai_generate_view(self, request):
        self._check_ai_permission(request)
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        form = AIGenerationForm(request.POST, request.FILES)
        if not form.is_valid():
            if 'image' in form.errors:
                return JsonResponse({'error': 'Прикрепите изображение для анализа.'}, status=400)
            return JsonResponse({'error': 'Выберите сохранённую модель.'}, status=400)
        test = request.POST.get('test') == '1'
        settings = PictImportSettings.current()
        ai_settings = PictAIImportSettings.current()
        image = form.cleaned_data['image']
        selected = request.POST.getlist('fields') if 'fields' in request.POST else None
        try:
            prompt, schema = build_context(ai_settings.context, settings, test=test, selected_fields=selected)
        except ValidationError as error:
            return JsonResponse({'error': error.messages[0]}, status=400)
        data = get_local_values(image.name, settings) if selected is None else {}
        raw = ''
        properties = schema['properties']
        diagnostics = AITestDiagnostics(len(properties.keys() & set(settings.enabled_fields))) if test else None

        def generation_error(message, status):
            response = {'error': message}
            if test:
                response.update(diagnostics.result(raw))
            return JsonResponse(response, status=status)

        if properties:
            try:
                raw = generate_text(
                    form.cleaned_data['model'], ai_settings, prompt, schema, image, diagnostics=diagnostics,
                )
            except ValidationError as error:
                return generation_error(error.messages[0], 400)
            except AIImportError as error:
                return generation_error(str(error), 502)
            if test:
                diagnostics.metrics['json_valid'] = False
            try:
                result = json.loads(raw)
            except (ValueError, RecursionError) as error:
                detail = describe_json_error(error) if isinstance(error, json.JSONDecodeError) else 'Ответ JSON слишком сложный.'
                return generation_error(detail, 422)
            if not isinstance(result, dict):
                return generation_error('Модель должна вернуть один объект JSON.', 422)
            data.update((field, value) for field, value in result.items() if field in properties)
        elif not data and 'photo' not in settings.enabled_fields:
            return JsonResponse({'error': 'Выберите поля для ИИ в настройках импорта JSON.'}, status=400)

        proposal = self.build_import_proposal(request, data, settings)
        if test:
            diagnostics.metrics['json_valid'] = True
            diagnostics.metrics['accepted_fields'] = len(proposal['values'].keys() & properties.keys())
            if 'photo' in settings.enabled_fields:
                proposal['values']['photo'] = image.name
            return JsonResponse(diagnostics.result(
                raw=raw,
                values={IMPORT_LABELS[key]: value for key, value in proposal['values'].items()},
                errors={IMPORT_LABELS[key]: value for key, value in proposal['errors'].items()},
                new_tags=proposal['new_tags'],
            ))
        return JsonResponse(proposal)

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if add and not context.get('is_popup'):
            ai_models = list(PictAIModel.objects.only('name'))
            saved_id = PictAIImportSettings.current().default_model_id
            context['pict_ai_models'] = ai_models
            context['pict_ai_default_model_id'] = _selected_ai_model_id(ai_models, saved_id)
        return super().render_change_form(request, context, add, change, form_url, obj)

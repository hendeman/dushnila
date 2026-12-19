import re
from decimal import Decimal
from urllib.parse import quote, urlsplit, urlunsplit

from django import forms
from django.core.exceptions import ValidationError

from .models import ContactRequest, LeadConnection, LeadSubmissionSettings
from .secrets import encrypt_secret
from .services.telegram_delivery import validate_proxy_url


REQUEST_TYPE_CHOICES = [
    (value, f'{label} (форма снята с сайта)' if value == ContactRequest.RequestType.EMAIL_MESSAGE else label)
    for value, label in ContactRequest.RequestType.choices
]


class CooldownHoursInput(forms.TextInput):
    saved_hours = None

    def format_value(self, value):
        if isinstance(value, Decimal):
            value = value.quantize(Decimal('0.01'))
        return super().format_value(value)

    def value_from_datadict(self, data, files, name):
        value = super().value_from_datadict(data, files, name)
        # При сохранении без правки интервала сохраняем его исходную точность.
        if self.saved_hours is not None and value == self.format_value(self.saved_hours):
            return self.saved_hours
        return value


class LeadSubmissionSettingsForm(forms.ModelForm):
    request_types = forms.MultipleChoiceField(
        label='Виды заявок', choices=REQUEST_TYPE_CHOICES, required=False, widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = LeadSubmissionSettings
        fields = ('limit_enabled', 'cooldown_hours', 'request_types')
        localized_fields = ('cooldown_hours',)
        widgets = {'cooldown_hours': CooldownHoursInput(attrs={'inputmode': 'decimal'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['cooldown_hours'].widget.saved_hours = self.initial.get('cooldown_hours')


class LeadConnectionForm(forms.ModelForm):
    request_types = forms.MultipleChoiceField(
        label='Типы заявок',
        choices=REQUEST_TYPE_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    recipients = forms.CharField(
        label='Получатели', required=False, widget=forms.Textarea(attrs={'rows': 4, 'cols': 50}),
        help_text='Один ID Telegram-чата или email на строку. Изменение списка применяется к новым отправкам; получатели накопленных отправок сохраняются.',
    )
    telegram_token = forms.CharField(label='Токен бота', required=False, max_length=200, widget=forms.PasswordInput(render_value=False))
    proxy_url = forms.CharField(
        label='Адрес прокси', required=False, max_length=500,
        widget=forms.PasswordInput(attrs={'type': 'text'}, render_value=False),
        help_text='Укажите IP:порт или имя хоста и порт. Схему HTTPS укажите только для HTTPS-прокси.',
    )
    proxy_username = forms.CharField(label='Логин прокси', required=False, max_length=255)
    proxy_password = forms.CharField(
        label='Пароль прокси', required=False, max_length=500, strip=False, widget=forms.PasswordInput,
    )
    clear_proxy = forms.BooleanField(label='Удалить сохранённый прокси', required=False)
    smtp_password = forms.CharField(label='Пароль SMTP', required=False, max_length=1000, strip=False, widget=forms.PasswordInput(render_value=False))
    clear_smtp_password = forms.BooleanField(
        label='Удалить сохранённый пароль SMTP',
        required=False,
        help_text='Если подключение включено и указан логин SMTP, пароль удалить нельзя. Сначала очистите логин или выключите подключение.',
    )

    class Meta:
        model = LeadConnection
        exclude = ('telegram_token_encrypted', 'proxy_url_encrypted', 'smtp_password_encrypted', 'configuration_error')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial['recipients'] = '\n'.join(self.instance.recipients or [])
        if not self.is_bound and self.initial.get('all_request_types', self.instance.all_request_types):
            self.initial['request_types'] = list(ContactRequest.RequestType.values)
        for field, stored in (
            ('telegram_token', 'telegram_token_encrypted'),
            ('smtp_password', 'smtp_password_encrypted'),
        ):
            if field not in self.fields:
                continue
            self.fields[field].help_text = (
                'Значение сохранено. Оставьте поле пустым, чтобы сохранить его.'
                if getattr(self.instance, stored) else 'Значение ещё не сохранено.'
            )
            self.fields[field].widget.attrs['autocomplete'] = 'new-password'
        if 'use_environment' in self.fields:
            self.fields['use_environment'].help_text = (
                'Использовать токен и тайм-ауты из .env. При включённом прокси его адрес также берётся из .env. '
                'Пустой список получателей использует TELEGRAM_CHAT_ID.'
            )
        if 'proxy_url' in self.fields:
            if self.instance.proxy_url_encrypted:
                self.fields['proxy_url'].help_text += ' Оставьте поля пустыми, чтобы сохранить прокси.'
            self.fields['proxy_url'].widget.attrs.update(autocomplete='off', spellcheck='false')
            self.fields['proxy_password'].widget.attrs['autocomplete'] = 'new-password'

    def clean_recipients(self):
        return [value.strip() for value in self.cleaned_data['recipients'].splitlines() if value.strip()]

    def clean_telegram_token(self):
        value = self.cleaned_data['telegram_token']
        if value and not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+', value):
            raise ValidationError('Токен должен иметь формат, выданный Telegram BotFather.')
        return value

    def clean_proxy_url(self):
        value = self.cleaned_data['proxy_url']
        if value and '://' not in value:
            value = 'http://' + value
        validate_proxy_url(value)
        return value

    def _clean_proxy(self, cleaned):
        address = cleaned.get('proxy_url')
        username = cleaned.get('proxy_username')
        password = cleaned.get('proxy_password')
        if cleaned.get('clear_proxy'):
            if address or username or password:
                self.add_error('clear_proxy', 'Выберите удаление или ввод нового прокси.')
            else:
                self.instance.proxy_url_encrypted = ''
                if not cleaned.get('use_environment'):
                    cleaned['proxy_enabled'] = False
            return
        if not address:
            if username or password:
                self.add_error('proxy_url', 'Укажите адрес прокси вместе с реквизитами.')
            return
        parsed = urlsplit(address)
        if username or password:
            if parsed.username is not None:
                self.add_error('proxy_url', 'Укажите реквизиты прокси в отдельных полях или в полном URL.')
                return
            if not username:
                self.add_error('proxy_username', 'Укажите логин прокси.')
                return
            credentials = f'{quote(username, safe="")}:{quote(password or "", safe="")}'
            address = urlunsplit((parsed.scheme, f'{credentials}@{parsed.netloc}', '', '', ''))
        try:
            self.instance.proxy_url_encrypted = encrypt_secret(address)
        except ValidationError as error:
            self.add_error('proxy_url', error)

    def clean(self):
        cleaned = super().clean()

        if cleaned.get('all_request_types'):
            cleaned['request_types'] = list(ContactRequest.RequestType.values)
        if cleaned.get('provider', self.instance.provider) == LeadConnection.Provider.TELEGRAM:
            self._clean_proxy(cleaned)
            if (cleaned.get('proxy_enabled') and not cleaned.get('use_environment')
                    and not self.instance.proxy_url_encrypted and not self.has_error('proxy_url')):
                self.add_error('proxy_enabled', 'Сначала добавьте прокси.')
        for field, stored in (
            ('telegram_token', 'telegram_token_encrypted'),
            ('smtp_password', 'smtp_password_encrypted'),
        ):
            value = cleaned.get(field)
            if value:
                try:
                    setattr(self.instance, stored, encrypt_secret(value))
                except ValidationError as error:
                    self.add_error(field, error)
        if cleaned.get('clear_smtp_password'):
            if cleaned.get('smtp_password'):
                self.add_error('clear_smtp_password', 'Выберите удаление или ввод нового пароля.')
            else:
                self.instance.smtp_password_encrypted = ''
        return cleaned

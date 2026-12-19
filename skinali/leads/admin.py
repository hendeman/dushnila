from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Max, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.html import format_html, format_html_join
from django.views.decorators.http import require_POST

from pict.admin import AdminImagePreviewMixin
from skinali.admin_mixins import SingletonAdminMixin, SuperuserAdminMixin
from skinali.proxy_check import DEFAULT_PROXY_CHECK_URL, PROXY_CHECK_TIMEOUT, ProxyCheckError, check_proxy

from .forms import LeadConnectionForm, LeadSubmissionSettingsForm
from .models import BlockedLeadIP, ContactRequest, ContactRequestDelivery, LeadConnection, LeadSubmissionSettings
from .secrets import decrypt_secret
from .services.contact_delivery import enqueue_connection_test, enqueue_contact_request, retry_failed_deliveries
from .services.delivery_errors import DeliveryConfigurationError
from .services.telegram_delivery import get_proxy_url, validate_proxy_url


def proxy_display_address(url):
    validate_proxy_url(url)
    if not url:
        return ''
    return urlsplit(url).netloc.rsplit('@', 1)[-1]


class ContactRequestDeliveryInline(admin.TabularInline):
    """Показывает служебные данные доставки прямо в карточке заявки."""

    model = ContactRequestDelivery
    extra = 0
    can_delete = False
    fields = [
        'connection',
        'channel',
        'recipient',
        'status',
        'attempts',
        'next_attempt_at',
        'sent_at',
        'external_message_id',
        'last_error',
    ]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class BlockedLeadIPInline(admin.TabularInline):
    model = BlockedLeadIP
    fields = ('ip_address',)
    extra = 1

    class Media:
        css = {'all': ('leads/css/blocked-ip-inline.css',)}

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(LeadSubmissionSettings)
class LeadSubmissionSettingsAdmin(SingletonAdminMixin, admin.ModelAdmin):
    form = LeadSubmissionSettingsForm
    fieldsets = (
        ('Ограничение заявок по IP', {'fields': ('limit_enabled', 'cooldown_hours', 'request_types')}),
    )
    inlines = [BlockedLeadIPInline]
    actions = None

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not self.model.objects.exists()


@admin.register(ContactRequest)
class ContactRequestAdmin(AdminImagePreviewMixin, admin.ModelAdmin):
    request_fields_by_type = {
        ContactRequest.RequestType.CALLBACK: [
            'name',
            'phone',
        ],
        ContactRequest.RequestType.QUESTION: [
            'name',
            'phone',
            'question',
        ],
        ContactRequest.RequestType.EMAIL_MESSAGE: [
            'name',
            'email',
            'comment',
        ],
        ContactRequest.RequestType.IMAGE_PURCHASE: [
            'name',
            'email',
            'comment',
            'image_number',
            'get_catalog_image_thumbnail',
        ],
        ContactRequest.RequestType.QUIZ: [
            'name',
            'phone',
            'get_quiz_answers',
        ],
        ContactRequest.RequestType.CALCULATOR_ORDER: [
            'name', 'phone', 'get_calculation_link',
        ],
    }
    service_fields = ['request_type', 'get_delivery_status', 'created_at']
    list_display = [
        'get_request_name',
        'phone',
        'email',
        'request_type',
        'get_delivery_channel',
        'get_delivery_status',
        'created_at',
    ]
    # Ссылку формируем сами, чтобы CSS-класс просмотра находился на самом <a>.
    list_display_links = None
    list_filter = ['request_type', 'created_at', ('deliveries__connection', admin.RelatedOnlyFieldListFilter)]
    search_fields = ['name', 'phone', 'email', 'question', 'comment', '=image_number']
    readonly_fields = [
        'get_catalog_image_thumbnail',
        'get_quiz_answers',
        'get_calculation_link',
        'get_delivery_status',
        'created_at',
        'ip_address',
        'user_agent',
        'ip_address_with_ban_action',
    ]
    add_fields = [
        'request_type',
        'name',
        'phone',
        'email',
        'question',
        'comment',
        'catalog_image',
        'image_number',
        'get_catalog_image_thumbnail',
        'created_at',
    ]
    ordering = ['-created_at', '-id']
    list_per_page = 50
    inlines = [ContactRequestDeliveryInline]
    actions = [
        'mark_selected_as_viewed',
        'queue_missing_deliveries',
        'retry_failed_deliveries',
    ]

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .select_related('catalog_image', 'quiz_submission')
            .prefetch_related('deliveries__connection')
        )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None:
            fields.append('request_type')
        return fields

    def get_fields(self, request, obj=None):
        if obj is None:
            return self.add_fields
        ip_field = 'ip_address_with_ban_action' if request.user.is_superuser else 'ip_address'
        metadata_fields = (ip_field, 'user_agent')
        request_fields = self.request_fields_by_type.get(obj.request_type)
        if request_fields is None:
            return [*self.add_fields, *metadata_fields]
        return [self.service_fields[0], *request_fields, *self.service_fields[1:], *metadata_fields]

    def get_urls(self):
        return [
            path(
                '<int:object_id>/ban-ip/', self.admin_site.admin_view(self.ban_ip_view),
                name='leads_contactrequest_ban_ip',
            ),
            *super().get_urls(),
        ]

    @method_decorator(require_POST)
    def ban_ip_view(self, request, object_id):
        if not request.user.is_superuser:
            raise PermissionDenied
        contact_request = get_object_or_404(ContactRequest, pk=object_id)
        if contact_request.ip_address:
            settings, _ = LeadSubmissionSettings.objects.get_or_create(pk=LeadSubmissionSettings.SINGLETON_PK)
            _, created = BlockedLeadIP.objects.get_or_create(
                ip_address=contact_request.ip_address, defaults={'settings': settings},
            )
            if created:
                self.log_change(request, contact_request, f'IP {contact_request.ip_address} добавлен в бан-лист.')
            self.message_user(request, f'IP {contact_request.ip_address} в бан-листе.')
        else:
            self.message_user(request, 'У заявки нет IP-адреса.', level=messages.WARNING)
        return redirect(reverse('admin:leads_contactrequest_change', args=[object_id], current_app=self.admin_site.name))

    @admin.display(description='IP-адрес', empty_value='—')
    def ip_address_with_ban_action(self, obj):
        if not obj.ip_address:
            return None
        if BlockedLeadIP.objects.filter(ip_address=obj.ip_address).exists():
            return f'{obj.ip_address} (в бан-листе)'
        return format_html(
            '{} &nbsp; <button type="submit" class="button" form="lead-ban-ip-form">Добавить в бан</button>',
            obj.ip_address,
        )

    def change_view(self, request, object_id, form_url='', extra_context=None):
        response = super().change_view(request, object_id, form_url, extra_context)
        if request.method == 'GET' and response.status_code == 200:
            updated = ContactRequest.objects.filter(
                pk=object_id,
                viewed_at__isnull=True,
            ).update(viewed_at=timezone.now())
            if updated:
                # Контекст бокового меню формируется до отметки просмотра.
                if hasattr(request, '_unviewed_contact_request_count'):
                    del request._unviewed_contact_request_count
                response.context_data['available_apps'] = self.admin_site.get_app_list(request)
        return response

    @admin.display(description='Имя', ordering='name')
    def get_request_name(self, obj):
        change_url = reverse('admin:leads_contactrequest_change', args=[obj.pk], current_app=self.admin_site.name)
        if obj.viewed_at:
            return format_html(
                '<a class="contact-request-name--viewed" href="{}">{}</a>',
                change_url,
                obj.name,
            )
        return format_html('<a href="{}">{}</a>', change_url, obj.name)

    @admin.display(description='Каналы')
    def get_delivery_channel(self, obj):
        return ', '.join(sorted({delivery.get_channel_display() for delivery in obj.deliveries.all()})) or '—'

    @admin.display(description='Статус')
    def get_delivery_status(self, obj):
        deliveries = list(obj.deliveries.all())
        if not deliveries:
            return 'Не поставлено в очередь'
        if len({delivery.status for delivery in deliveries}) == 1:
            return deliveries[0].get_status_display()
        sent = sum(delivery.status == ContactRequestDelivery.Status.SENT for delivery in deliveries)
        failed = sum(delivery.status == ContactRequestDelivery.Status.FAILED for delivery in deliveries)
        return f'Отправлено {sent} из {len(deliveries)}; ошибок: {failed}'

    @admin.display(description='Миниатюра')
    def get_catalog_image_thumbnail(self, obj):
        if not obj or not obj.catalog_image:
            return '—'
        return self.render_image_preview(
            obj.catalog_image.photo,
            alt_text=f'Изображение № {obj.image_number or obj.catalog_image.name}',
            width=150,
        )

    @admin.display(description='Ответы квиза')
    def get_quiz_answers(self, obj):
        submission = getattr(obj, 'quiz_submission', None) if obj else None
        if submission is None:
            return '—'
        rows = (
            (
                answer.get('question', 'Вопрос'),
                answer.get('answer') or 'Не указано',
            )
            for answer in submission.answers
        )
        return format_html_join(
            '',
            '<div style="margin-bottom:10px"><strong>{}</strong><br>{}</div>',
            rows,
        )

    @admin.display(description='Ссылка на расчёт')
    def get_calculation_link(self, obj):
        if not obj or not obj.calculation_url:
            return '—'
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer">Открыть расчёт</a>',
            obj.calculation_url,
        )

    @admin.action(description='Отправить выбранные заявки в активные подключения')
    def queue_missing_deliveries(self, request, queryset):
        created_count = sum(enqueue_contact_request(item) for item in queryset.iterator())
        self.message_user(request, f'Создано доставок: {created_count}.')

    @admin.action(description='Просмотреть выбранные заявки', permissions=['change'])
    def mark_selected_as_viewed(self, request, queryset):
        updated = queryset.filter(viewed_at__isnull=True).update(viewed_at=timezone.now())
        self.message_user(request, f'Отмечено как просмотренные: {updated}.')

    @admin.action(description='Повторить выбранные неотправленные доставки')
    def retry_failed_deliveries(self, request, queryset):
        updated = retry_failed_deliveries(ContactRequestDelivery.objects.filter(contact_request__in=queryset))
        self.message_user(request, f'Поставлено в очередь: {updated}.')


@admin.register(LeadConnection)
class LeadConnectionAdmin(SuperuserAdminMixin, admin.ModelAdmin):
    form = LeadConnectionForm
    list_display = ('name', 'provider', 'recipient_summary', 'is_enabled', 'connection_status', 'pending_count', 'failed_count', 'last_success')
    list_filter = ('provider', 'is_enabled')
    search_fields = ('name',)
    readonly_fields = ('connection_status', 'delivery_summary', 'last_test_result', 'updated_at')
    list_per_page = 50

    class Media:
        js = ('sitecontent/js/lead-connection.js',)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _pending=Count('deliveries', filter=Q(deliveries__status__in=['pending', 'processing', 'retry'])),
            _failed=Count('deliveries', filter=Q(deliveries__status='failed', deliveries__contact_request__isnull=False)),
            _last_success=Max('deliveries__sent_at'),
        )

    def get_readonly_fields(self, request, obj=None):
        return (*self.readonly_fields, 'provider') if obj else self.readonly_fields

    def get_fieldsets(self, request, obj=None):
        fieldsets = [
            ('Основное', {'fields': ('name', 'provider', 'is_enabled')}),
            ('Получатели и правила', {'fields': ('recipients', 'all_request_types', 'request_types')}),
        ]
        if obj is None or obj.provider == LeadConnection.Provider.TELEGRAM:
            fieldsets.append(('Telegram', {'fields': ('use_environment', 'telegram_token'), 'classes': ('lead-telegram',)}))
            fieldsets.append(('Прокси для вызовов API', {
                'fields': ('proxy_enabled', 'proxy_url', 'proxy_username', 'proxy_password', 'clear_proxy'),
                'classes': ('lead-telegram', 'lead-proxy'),
            }))
        if obj is None or obj.provider == LeadConnection.Provider.EMAIL:
            fieldsets.append(('Email', {'fields': ('smtp_host', 'smtp_port', 'smtp_security', 'smtp_username', 'smtp_password', 'clear_smtp_password', 'from_email', 'from_name'), 'classes': ('lead-email',)}))
        fieldsets.extend([
            ('Дополнительные настройки', {'fields': ('connect_timeout', 'read_timeout'), 'classes': ('collapse',), 'description': 'Для SMTP используется тайм-аут ответа. Настройки Telegram из окружения имеют собственные тайм-ауты.'}),
            ('Проверка и состояние', {'fields': ('connection_status', 'delivery_summary', 'last_test_result', 'updated_at')}),
        ])
        return fieldsets

    def get_urls(self):
        return [
            path(
                '<int:object_id>/proxy-check/', self.admin_site.admin_view(self.proxy_check_view),
                name='leads_leadconnection_proxy_check',
            ),
        ] + super().get_urls()

    @method_decorator(require_POST)
    def proxy_check_view(self, request, object_id):
        if not self.has_change_permission(request):
            raise PermissionDenied
        connection = get_object_or_404(LeadConnection, pk=object_id, provider=LeadConnection.Provider.TELEGRAM)
        url = request.POST.get('proxy_check_url', '').strip() or DEFAULT_PROXY_CHECK_URL
        try:
            proxy = get_proxy_url(connection)
            validate_proxy_url(proxy)
            result = check_proxy(proxy, url)
        except ValidationError as error:
            return JsonResponse({'error': error.messages[0]}, status=400)
        except ProxyCheckError as error:
            return JsonResponse({'working': False, 'error': str(error)})
        if connection.proxy_check_url != url:
            updated = LeadConnection.objects.filter(
                pk=connection.pk, use_environment=connection.use_environment,
                proxy_url_encrypted=connection.proxy_url_encrypted,
            ).update(proxy_check_url=url)
            if not updated:
                return JsonResponse({'error': 'Настройки прокси изменились. Обновите страницу.'}, status=409)
        return JsonResponse({'working': True, 'proxy_check_url': url, **result})

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if obj is None or obj.provider == LeadConnection.Provider.TELEGRAM:
            saved = LeadConnection.objects.filter(pk=obj.pk).first() if obj and request.method == 'POST' else obj
            context.update(
                proxy_check_default=DEFAULT_PROXY_CHECK_URL, proxy_check_timeout=PROXY_CHECK_TIMEOUT,
                proxy_check_url=saved.proxy_check_url if saved else DEFAULT_PROXY_CHECK_URL,
                proxy_saved_environment=saved.use_environment if saved else False,
            )
            try:
                context['proxy_environment_address'] = proxy_display_address(settings.TELEGRAM_PROXY_URL)
            except ValidationError:
                pass
            if saved:
                try:
                    context['proxy_local_address'] = proxy_display_address(decrypt_secret(saved.proxy_url_encrypted))
                    address = context.get('proxy_environment_address' if saved.use_environment else 'proxy_local_address')
                    if address:
                        context['proxy_check_action'] = reverse(
                            'admin:leads_leadconnection_proxy_check', args=[saved.pk], current_app=self.admin_site.name,
                        )
                except ValidationError as error:
                    context['proxy_address_error'] = error.messages[0]
        return super().render_change_form(request, context, add, change, form_url, obj)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request) and (obj is None or not obj.deliveries.exists())

    def save_model(self, request, obj, form, change):
        obj.configuration_error = ''
        super().save_model(request, obj, form, change)

    @admin.display(description='Получатели')
    def recipient_summary(self, obj):
        return ', '.join(obj.get_recipients()) or 'Не указаны'

    @admin.display(description='Состояние')
    def connection_status(self, obj):
        if obj.configuration_error:
            return obj.configuration_error
        if not obj.is_enabled:
            return 'Выключено; обычные отправки приостановлены'
        if getattr(obj, '_failed', 0):
            return 'Есть ошибки отправки'
        if getattr(obj, '_last_success', None):
            return 'Есть успешные отправки'
        return 'Ожидает отправки или проверки'

    @admin.display(description='В очереди', ordering='_pending')
    def pending_count(self, obj):
        return obj._pending

    @admin.display(description='Ошибок', ordering='_failed')
    def failed_count(self, obj):
        return obj._failed

    @admin.display(description='Последняя успешная отправка', ordering='_last_success')
    def last_success(self, obj):
        return timezone.localtime(obj._last_success).strftime('%d.%m.%Y %H:%M') if obj._last_success else '—'

    @admin.display(description='Доставки')
    def delivery_summary(self, obj):
        if not obj.pk:
            return 'Сохраните подключение.'
        return format_html(
            'В очереди: {}. Ошибок: {}. Последняя успешная отправка: {}. <a href="{}?deliveries__connection__id__exact={}">Открыть заявки</a>',
            obj._pending, obj._failed, self.last_success(obj), reverse('admin:leads_contactrequest_changelist', current_app=self.admin_site.name), obj.pk,
        )

    @admin.display(description='Последняя проверка')
    def last_test_result(self, obj):
        if not obj.pk:
            return 'Проверка ещё не выполнялась.'
        latest = obj.deliveries.filter(test_batch_id__isnull=False).order_by('-created_at', '-pk').first()
        if latest is None:
            return 'Проверка ещё не выполнялась.'
        return format_html_join('', '<div>{} — {} ({}) {}</div>', (
            (delivery.recipient, delivery.get_status_display(), timezone.localtime(delivery.updated_at).strftime('%d.%m.%Y %H:%M'), delivery.last_error)
            for delivery in obj.deliveries.filter(test_batch_id=latest.test_batch_id).order_by('pk')
        ))

    def handle_delivery_action(self, request, obj):
        if '_test_connection' in request.POST:
            try:
                count = enqueue_connection_test(obj)
            except (ValidationError, DeliveryConfigurationError) as error:
                text = '; '.join(error.messages) if isinstance(error, ValidationError) else str(error)
                self.message_user(request, text, level=messages.ERROR)
            else:
                self.log_change(request, obj, 'Запрошена тестовая отправка.')
                self.message_user(request, f'Тестовых сообщений в очереди: {count}. Результат появится после запуска обработчика; обновите страницу.')
        elif '_retry_deliveries' in request.POST:
            count = retry_failed_deliveries(obj.deliveries.filter(contact_request__isnull=False))
            self.log_change(request, obj, f'Повторно поставлено доставок: {count}.')
            self.message_user(request, f'Повторно поставлено доставок: {count}. Выключенные подключения ожидают включения.')
        else:
            return None
        return redirect(reverse('admin:leads_leadconnection_change', args=[obj.pk], current_app=self.admin_site.name))

    def response_add(self, request, obj, post_url_continue=None):
        return self.handle_delivery_action(request, obj) or super().response_add(request, obj, post_url_continue)

    def response_change(self, request, obj):
        return self.handle_delivery_action(request, obj) or super().response_change(request, obj)

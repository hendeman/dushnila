from datetime import timedelta
from ipaddress import IPv6Address, ip_address

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from ..models import BlockedLeadIP, ContactRequest, LeadSubmissionSettings
from .contact_delivery import enqueue_contact_request


def get_client_ip(request):
    # Адрес определяет веб-сервер. Клиентские заголовки пересылки не используем.
    raw_address = request.META.get('REMOTE_ADDR') or ''
    if '%' in raw_address:
        return None
    try:
        address = ip_address(raw_address.strip())
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return str(address)


def _is_blocked(ip, request_type):
    settings = LeadSubmissionSettings.objects.filter(pk=LeadSubmissionSettings.SINGLETON_PK)
    # Первая операция получает блокировку записи SQLite до чтения истории заявок.
    settings.update(limit_enabled=F('limit_enabled'))
    if BlockedLeadIP.objects.filter(ip_address=ip).exists():
        return True
    limit = settings.filter(limit_enabled=True).first()
    if limit is None or request_type not in limit.request_types:
        return False
    interval = timedelta(microseconds=int(limit.cooldown_hours * 3_600_000_000))
    return ContactRequest.objects.filter(
        ip_address=ip,
        request_type__in=limit.request_types,
        created_at__gt=timezone.now() - interval,
    ).exists()


@transaction.atomic
def save_public_contact_request(request, request_type, *, save_related=None, **fields):
    """Проверяет IP и атомарно сохраняет заявку, связанные данные и доставки."""
    ip = get_client_ip(request)
    if ip is not None and _is_blocked(ip, request_type):
        return None
    contact_request = ContactRequest.objects.create(
        request_type=request_type,
        ip_address=ip,
        user_agent=request.META.get('HTTP_USER_AGENT') or '',
        **fields,
    )
    if save_related is not None:
        save_related(contact_request=contact_request)
    enqueue_contact_request(contact_request)
    return contact_request

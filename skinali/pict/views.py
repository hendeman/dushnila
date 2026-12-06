import logging
from datetime import timedelta
from hashlib import sha256
from heapq import nsmallest
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, F, IntegerField, Prefetch, Q, Value
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from django.views.generic import DetailView, ListView, TemplateView
from leads.models import ContactRequest
from leads.services.contact_delivery import enqueue_contact_request
from sitecontent.models import CatalogSearchSettings, SitePage
from sorl.thumbnail.shortcuts import get_thumbnail

from .forms import (
    CallbackContactForm,
    CalculatorOrderContactForm,
    CatalogSearchForm,
    EmailCommentContactForm,
    ImagePurchaseContactForm,
    QuestionContactForm,
)
from .models import *
from .services.favorites import (
    FAVORITES_IMPORT_LIMIT_MESSAGE,
    FAVORITES_LIMIT_MESSAGE,
    FAVORITES_PENDING_ADDED_SESSION_KEY,
    FAVORITES_PENDING_IMPORT_SESSION_KEY,
    FAVORITES_SESSION_KEY,
    MAX_FAVORITES,
    build_favorites_share_url,
    clear_pending_favorites_import,
    get_favorite_ids,
    get_new_favorite_ids,
    get_pending_added_favorite_ids,
    get_pending_favorites_import,
    get_published_favorite_ids,
    read_favorites_share_token,
)
from .search import (
    SEARCH_QUERY_PARAMETER,
    apply_catalog_search,
    format_image_count,
)
CONTACT_SUCCESS_MESSAGE = (
    'Спасибо! Заявка отправлена.\n'
    'Скоро мы с Вами свяжемся😊'
)
CATALOG_PAGE_SIZE = 30
CATALOG_LARGE_THUMBNAIL_GEOMETRY = '1920'
CATALOG_LARGE_THUMBNAIL_QUALITY = 90
MAX_CATALOG_COLORS = 3
ALL_FINISHED_WORK_TYPES = 'all'
CONTACT_FORM_CLASSES = {
    CallbackContactForm.form_kind: CallbackContactForm,
    QuestionContactForm.form_kind: QuestionContactForm,
    EmailCommentContactForm.form_kind: EmailCommentContactForm,
    ImagePurchaseContactForm.form_kind: ImagePurchaseContactForm,
    CalculatorOrderContactForm.form_kind: CalculatorOrderContactForm,
}
logger = logging.getLogger(__name__)


def set_page_metadata(
    context,
    request,
    *,
    page_title,
    meta_description,
    canonical_path,
    page_number=1,
    noindex=False,
    breadcrumbs=(),
):
    """Добавляет единообразные SEO-метаданные и хлебные крошки странице."""
    if page_number > 1:
        canonical_path += '?' + urlencode({'page': page_number})
    public_origin = settings.PUBLIC_SITE_ORIGIN.rstrip('/')

    # Видимые ссылки остаются относительными, а поисковые сигналы всегда указывают
    # на единственный публичный домен независимо от Host входящего запроса.
    def public_url(path):
        return f'{public_origin}/{path.lstrip("/")}'

    context['page_title'] = page_title
    context['meta_description'] = meta_description
    context['canonical_url'] = public_url(canonical_path)
    context['meta_robots'] = 'noindex,follow' if noindex else ''
    def breadcrumb_name(name):
        if isinstance(name, SitePage.Code):
            page = SitePage.for_request(request).get(name)
            return page.navigation_title if page is not None else name.label
        return name

    context['breadcrumbs'] = tuple(
        {
            'name': breadcrumb_name(name),
            'url': path or canonical_path,
            'absolute_url': public_url(path or canonical_path),
        }
        for name, path in breadcrumbs
    )
    return context


def resolve_site_page_metadata(
    page_code,
    request,
    *,
    default_page_title,
    default_meta_description,
    page_number=1,
):
    """Подставляет управляемые SEO-поля постоянной страницы при их наличии."""
    site_page = SitePage.for_request(request).get(page_code)
    if site_page is None:
        return default_page_title, default_meta_description

    custom_title = site_page.seo_title.strip()
    if custom_title:
        if page_number > 1:
            custom_title += f' — страница {page_number}'
        page_title = f'{custom_title} | ОДИУМ'
    else:
        page_title = default_page_title

    return (
        page_title,
        site_page.resolve_seo_value(
            'seo_description',
            default_meta_description,
        ),
    )


def get_finished_work_gallery_queryset():
    return (
        FinishedWork.objects.published()
        .select_related('catalog_image')
        .order_by('-created_at', '-id')
    )


def get_weekly_finished_works():
    today = timezone.localdate(timezone=timezone.get_default_timezone())
    week_start = today - timedelta(days=today.weekday())
    queryset = get_finished_work_gallery_queryset().order_by()
    work_ids = queryset.values_list('pk', flat=True).iterator()

    # Дата понедельника задаёт порядок на неделю. Публикация работы не меняет порядок остальных.
    selected_ids = nsmallest(
        3,
        work_ids,
        key=lambda work_id: sha256(f'{week_start}:{work_id}'.encode('ascii')).digest(),
    )
    works_by_id = queryset.in_bulk(selected_ids)
    return [works_by_id[work_id] for work_id in selected_ids if work_id in works_by_id]


def with_published_finished_works(queryset):
    """Загружает работы всей страницы одним запросом, без запросов из карточек."""
    return queryset.prefetch_related(Prefetch(
        'finished_works',
        queryset=get_finished_work_gallery_queryset(),
        to_attr='published_finished_works',
    ))


def get_similar_picture_queryset(picture, *, limit=10):
    """Ранжирует опубликованные изображения по общим тегам и справочникам."""
    category_ids = [category.pk for category in picture.cat.all()]
    tag_ids = [tag.pk for tag in picture.tags.all()]
    color_ids = [color.pk for color in picture.color.all()]

    def match_count(relation, values):
        if not values:
            return Value(0, output_field=IntegerField())
        return Count(
            relation,
            filter=Q(**{f'{relation}__in': values}),
            distinct=True,
        )

    return with_published_finished_works(
        Pict.objects.published()
        .exclude(pk=picture.pk)
        .annotate(
            matching_tags=match_count('tags', tag_ids),
            matching_categories=match_count('cat', category_ids),
            matching_colors=match_count('color', color_ids),
        )
        .annotate(
            similarity_score=(
                F('matching_tags') * 3
                + F('matching_categories') * 2
                + F('matching_colors')
            ),
        )
        .filter(similarity_score__gt=0)
        .order_by('-similarity_score', '-updated_at', '-id')
        .prefetch_related('tags', 'cat')[:limit]
    )


class FavoritesContextMixin:
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        favorite_ids = get_favorite_ids(self.request)
        context['favorite_ids'] = favorite_ids
        context['favorites_count'] = len(favorite_ids)
        return context


class PictHome(FavoritesContextMixin, TemplateView):
    template_name = 'pict/index.html'

    def get(self, request, *args, **kwargs):
        if 'product-number' in request.GET:
            query_string = urlencode({
                SEARCH_QUERY_PARAMETER: request.GET.get('product-number', ''),
            })
            return redirect(f'{reverse("skinali")}?{query_string}')
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Главная страница'
        context['weekly_finished_works'] = get_weekly_finished_works()
        page_title, meta_description = resolve_site_page_metadata(
            SitePage.Code.HOME,
            self.request,
            default_page_title='Скинали из стекла для кухни | ОДИУМ',
            default_meta_description=(
                'Скинали из стекла для кухни: каталог изображений, '
                'услуги дизайнера и примеры готовых работ ОДИУМ.'
            ),
        )
        return set_page_metadata(
            context,
            self.request,
            page_title=page_title,
            meta_description=meta_description,
            canonical_path=reverse('home'),
        )


class ColorFilterMixin:
    def get_selected_color_slugs(self):
        if not hasattr(self, 'selected_color_slugs'):
            selected_slugs = []
            for raw_slug in self.request.GET.getlist('color'):
                slug = raw_slug.strip()
                if slug and slug not in selected_slugs:
                    selected_slugs.append(slug)
                if len(selected_slugs) == MAX_CATALOG_COLORS:
                    break
            self.selected_color_slugs = tuple(selected_slugs)
        return self.selected_color_slugs

    def filter_queryset_by_selected_colors(self, queryset):
        # Последовательные M2M-фильтры создают отдельное соединение для каждого
        # цвета: изображение обязано иметь все выбранные цвета одновременно.
        for color_slug in self.get_selected_color_slugs():
            queryset = queryset.filter(color__slug_color=color_slug)
        return queryset

    @staticmethod
    def build_color_query(color_slugs):
        return urlencode([('color', color_slug) for color_slug in color_slugs])

    def build_color_url(self, color_slugs):
        color_query = self.build_color_query(color_slugs)
        return (
            f'{self.request.path}?{color_query}'
            if color_query else self.request.path
        )

    def get_color_filter_context(self, *, enabled=True):
        selected_color_slugs = self.get_selected_color_slugs() if enabled else ()
        color_list = list(Color.objects.all()) if enabled else []
        color_by_slug = {color.slug_color: color for color in color_list}
        selected_colors = tuple(
            color_by_slug[color_slug]
            for color_slug in selected_color_slugs
            if color_slug in color_by_slug
        )
        selected_color_set = set(selected_color_slugs)
        color_options = []
        for color in color_list:
            is_selected = color.slug_color in selected_color_set
            if is_selected:
                target_slugs = tuple(
                    color_slug for color_slug in selected_color_slugs
                    if color_slug != color.slug_color
                )
                toggle_url = self.build_color_url(target_slugs)
                can_toggle = True
            elif len(selected_color_slugs) < MAX_CATALOG_COLORS:
                target_slugs = selected_color_slugs + (color.slug_color,)
                toggle_url = self.build_color_url(target_slugs)
                can_toggle = True
            else:
                toggle_url = ''
                can_toggle = False
            color_options.append({
                'color': color,
                'is_selected': is_selected,
                'can_toggle': can_toggle,
                'toggle_url': toggle_url,
            })

        color_query = self.build_color_query(selected_color_slugs)
        return {
            'col': selected_color_slugs[0] if len(selected_color_slugs) == 1 else '',
            'col_ru': selected_colors[0] if len(selected_colors) == 1 else '',
            'color_list': color_list,
            'color_options': color_options,
            'selected_color_slugs': selected_color_slugs,
            'selected_colors': selected_colors,
            'selected_color_names': ', '.join(str(color) for color in selected_colors),
            'color_query': color_query,
            'color_reset_url': self.request.path,
            'max_catalog_colors': MAX_CATALOG_COLORS,
        }


class SkinaliMix(ColorFilterMixin, FavoritesContextMixin, ListView):
    template_name = 'pict/skinali.html'
    paginate_by = CATALOG_PAGE_SIZE

    @staticmethod
    def get_catalog_queryset():
        # Популярные изображения идут первыми, а внутри обеих групп сохраняется
        # прежний порядок от новых записей к старым.
        return with_published_finished_works(
            Pict.objects.published()
            .order_by('-is_popular', '-id')
            .prefetch_related('tags', 'cat')
        )

    def is_search_requested(self):
        return SEARCH_QUERY_PARAMETER in self.request.GET

    def get_search_form(self):
        if not hasattr(self, 'search_form'):
            data = self.request.GET if self.is_search_requested() else None
            self.search_form = CatalogSearchForm(data=data)
        return self.search_form

    def filter_catalog_queryset(self, queryset):
        return queryset

    def get_route_category(self):
        category_slug = self.kwargs.get('slug_cat')
        if not category_slug:
            return None
        if not hasattr(self, 'route_category'):
            self.route_category = get_object_or_404(Category, slug=category_slug)
        return self.route_category

    def get_search_base_url(self):
        route_category = self.get_route_category()
        return (
            route_category.get_absolute_url()
            if route_category else reverse('skinali')
        )

    def get_queryset(self):
        route_category = self.get_route_category()
        queryset = self.get_catalog_queryset()
        if not self.is_search_requested():
            return self.filter_catalog_queryset(queryset)

        search_form = self.get_search_form()
        if not search_form.is_valid():
            return queryset.none()
        if route_category:
            # Поиск из категории не выходит за пределы выбранного раздела.
            queryset = queryset.filter(cat=route_category)
        parsed_query = search_form.parsed_query
        use_lemmatization = (
            CatalogSearchSettings.is_lemmatization_enabled()
            if parsed_query.image_number is None else True
        )
        return apply_catalog_search(
            queryset, parsed_query, use_lemmatization=use_lemmatization,
        )

    def get_popular_tags(self):
        publication_filter = Q(tags__is_published=True)

        return TagPict.objects.annotate(
            total=Count('tags', filter=publication_filter, distinct=True)
        ).filter(total__gt=0).order_by('-total', 'tag')[:10]

    @staticmethod
    def get_catalog_categories():
        return Category.objects.all()

    def get_context_data(self, *, object_list=None, **kwargs):
        context = super().get_context_data(**kwargs)
        is_search = self.is_search_requested()
        search_form = self.get_search_form()
        search_is_valid = is_search and search_form.is_valid()
        color_filter_context = self.get_color_filter_context(enabled=not is_search)
        context.update(color_filter_context)
        selected_color_slugs = color_filter_context['selected_color_slugs']
        selected_colors = color_filter_context['selected_colors']
        color_query = color_filter_context['color_query']
        route_category = self.get_route_category()
        selected_category = route_category
        context['title'] = 'Результаты поиска' if is_search else 'Каталог скинали'
        default_catalog_heading = (
            f'Изображения для скинали: {selected_category}'
            if selected_category else 'Каталог изображений для скинали'
        )
        context['catalog_heading'] = (
            selected_category.resolve_seo_value('seo_h1', default_catalog_heading)
            if selected_category else default_catalog_heading
        )
        context['catalog_intro'] = (
            selected_category.intro_text.strip() if selected_category else ''
        )
        context['cat_name'] = selected_category or 'Каталог скинали'
        context['selected_category'] = selected_category
        context['search_form'] = search_form
        context['search_base_url'] = self.get_search_base_url()
        context['search_scope_category'] = route_category
        context['is_search'] = is_search
        context['search_is_valid'] = search_is_valid
        context['list_cat'] = (
            Category.objects.none()
            if is_search else self.get_catalog_categories()
        )
        context['list_tag'] = () if is_search else self.get_popular_tags()

        if search_is_valid:
            parsed_query = search_form.parsed_query
            context['search_query'] = self.request.GET.get(SEARCH_QUERY_PARAMETER, '')
            context['col_tag'] = '&' + urlencode({
                SEARCH_QUERY_PARAMETER: parsed_query.normalized,
            })
            context['search_result_count'] = context['paginator'].count
            context['search_result_summary'] = format_image_count(
                context['search_result_count'],
            )
            context['search_terms'] = self.get_search_term_links(parsed_query.terms)
        else:
            context['search_query'] = self.request.GET.get(SEARCH_QUERY_PARAMETER, '')
            context['col_tag'] = f'&{color_query}' if color_query else ''
            context['search_result_count'] = 0
            context['search_terms'] = ()

        result_count = context['paginator'].count
        is_empty_category = bool(selected_category) and result_count == 0
        noindex = is_search or bool(selected_color_slugs) or is_empty_category
        if selected_category:
            category_name = str(selected_category)
            canonical_path = selected_category.get_absolute_url()
            page_title = selected_category.resolve_seo_value(
                'seo_title',
                default_catalog_heading,
            )
            default_meta_description = (
                f'Изображения для скинали в категории «{category_name}». '
                'Выберите подходящий вариант в каталоге ОДИУМ.'
            )
            meta_description = selected_category.resolve_seo_value(
                'seo_description',
                default_meta_description,
            )
        else:
            canonical_path = reverse('skinali')
            page_title = context['catalog_heading']
            meta_description = (
                'Каталог изображений для скинали из стекла: '
                'сюжеты по темам, категориям и цветам.'
            )

        page_number = context['page_obj'].number if not noindex else 1
        if page_number > 1:
            page_title += f' — страница {page_number}'
        full_page_title = f'{page_title} | ОДИУМ'
        if not selected_category:
            full_page_title, meta_description = resolve_site_page_metadata(
                SitePage.Code.CATALOG,
                self.request,
                default_page_title=full_page_title,
                default_meta_description=meta_description,
                page_number=page_number,
            )
        breadcrumbs = [
            (SitePage.Code.HOME, reverse('home')),
            (
                SitePage.Code.CATALOG,
                None if not selected_category and not is_search else reverse('skinali'),
            ),
        ]
        if selected_category:
            breadcrumbs.append((
                str(selected_category),
                selected_category.get_absolute_url() if is_search else None,
            ))
        if is_search:
            breadcrumbs.append(('Результаты поиска', None))
        return set_page_metadata(
            context,
            self.request,
            page_title=full_page_title,
            meta_description=meta_description,
            canonical_path=canonical_path,
            page_number=page_number,
            noindex=noindex,
            breadcrumbs=breadcrumbs,
        )

    def get_search_term_links(self, terms):
        search_base_url = self.get_search_base_url()
        links = []
        for index, term in enumerate(terms):
            remaining_terms = terms[:index] + terms[index + 1:]
            remove_url = search_base_url
            if remaining_terms:
                remove_url += '?' + urlencode({
                    SEARCH_QUERY_PARAMETER: ' '.join(remaining_terms),
                })
            links.append({'label': term, 'remove_url': remove_url})
        return links


class SkinaliAll(SkinaliMix):

    def filter_catalog_queryset(self, queryset):
        return self.filter_queryset_by_selected_colors(queryset)


@require_safe
def pict_large_preview(request, slug):
    """Создаёт крупное превью только при обращении к опубликованному изображению."""
    picture = get_object_or_404(Pict.objects.published().only('photo', 'name'), slug=slug)
    if not picture.photo:
        raise Http404('Изображение не найдено.')
    original_url = picture.photo.url
    preview_url = original_url
    try:
        thumbnail = get_thumbnail(
            picture.photo,
            CATALOG_LARGE_THUMBNAIL_GEOMETRY,
            quality=CATALOG_LARGE_THUMBNAIL_QUALITY,
        )
        if thumbnail.exists():
            preview_url = thumbnail.url
        else:
            logger.warning('Крупное превью изображения %s отсутствует.', slug)
    except Exception:
        logger.exception('Не удалось создать крупное превью изображения %s.', slug)

    response = redirect(preview_url)
    response['Cache-Control'] = 'no-store'
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


class PictDetail(FavoritesContextMixin, DetailView):
    model = Pict
    template_name = 'pict/pict_detail.html'
    context_object_name = 'picture'
    slug_field = 'slug'
    slug_url_kwarg = 'slug'

    def get_queryset(self):
        return with_published_finished_works(
            Pict.objects.published().prefetch_related('cat', 'tags', 'color'),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        picture = self.object
        context['title'] = picture.get_page_heading()
        context['page_description'] = picture.get_page_description()
        context['large_thumbnail_geometry'] = CATALOG_LARGE_THUMBNAIL_GEOMETRY
        context['large_thumbnail_quality'] = CATALOG_LARGE_THUMBNAIL_QUALITY
        context['similar_pictures'] = get_similar_picture_queryset(picture)
        context['absolute_photo_url'] = (
            f'{settings.PUBLIC_SITE_ORIGIN.rstrip("/")}/'
            f'{picture.photo.url.lstrip("/")}'
        )
        return set_page_metadata(
            context,
            self.request,
            page_title=picture.get_page_title(),
            meta_description=picture.get_meta_description(),
            canonical_path=picture.get_absolute_url(),
            breadcrumbs=(
                (SitePage.Code.HOME, reverse('home')),
                (SitePage.Code.CATALOG, reverse('skinali')),
                (f'Изображение №{picture.name}', None),
            ),
        )


class SkinaliSlug(SkinaliMix):

    def filter_catalog_queryset(self, queryset):
        queryset = queryset.filter(cat=self.get_route_category())
        return self.filter_queryset_by_selected_colors(queryset)


class PictTag(ColorFilterMixin, FavoritesContextMixin, ListView):
    template_name = 'pict/tag.html'
    paginate_by = CATALOG_PAGE_SIZE

    def get_tag(self):
        if not hasattr(self, 'tag'):
            self.tag = get_object_or_404(
                TagPict,
                slug=self.kwargs['tag_slug'],
            )
        return self.tag

    def get_context_data(self, *, object_list=None, **kwargs):
        context = super().get_context_data(**kwargs)
        tag = self.get_tag()
        color_filter_context = self.get_color_filter_context()
        context.update(color_filter_context)
        selected_color_slugs = color_filter_context['selected_color_slugs']
        color_query = color_filter_context['color_query']
        context['col_tag'] = f'&{color_query}' if color_query else ''
        result_count = context['paginator'].count
        page_number = context['page_obj'].number
        metadata_page_number = 1 if selected_color_slugs else page_number
        page_suffix = (
            f' — страница {metadata_page_number}'
            if metadata_page_number > 1 else ''
        )

        default_heading = f'Изображения с тегом «{tag.tag}»'
        default_page_title = f'Изображения для скинали: {tag.tag}'
        default_meta_description = (
            f'{format_image_count(result_count)} для скинали '
            f'по теме «{tag.tag}». '
            'Выберите подходящий вариант из каталога ОДИУМ.'
        )
        context['title'] = tag.resolve_seo_value('seo_h1', default_heading)
        context['tag'] = tag
        context['tag_intro'] = tag.intro_text.strip()
        context['result_count'] = result_count
        context['result_summary'] = format_image_count(result_count)
        return set_page_metadata(
            context,
            self.request,
            page_title=(
                f'{tag.resolve_seo_value("seo_title", default_page_title)}'
                f'{page_suffix} | ОДИУМ'
            ),
            meta_description=tag.resolve_seo_value(
                'seo_description',
                default_meta_description,
            ),
            canonical_path=tag.get_absolute_url(),
            page_number=metadata_page_number,
            noindex=bool(selected_color_slugs) or result_count == 0,
            breadcrumbs=(
                (SitePage.Code.HOME, reverse('home')),
                (SitePage.Code.CATALOG, reverse('skinali')),
                (tag.tag, None),
            ),
        )

    def get_queryset(self):
        queryset = with_published_finished_works(
            Pict.objects.published().filter(tags=self.get_tag())
            .prefetch_related('tags', 'cat'),
        )
        return self.filter_queryset_by_selected_colors(queryset)


class FinishedWorkList(FavoritesContextMixin, ListView):
    model = FinishedWork
    template_name = 'pict/finished_works.html'
    context_object_name = 'finished_works'
    paginate_by = 30

    def get_selected_skinali_type(self):
        if not hasattr(self, 'selected_skinali_type'):
            requested_type = self.request.GET.get('skinali_type')
            if (
                requested_type is None
                and self.request.GET.get('category', '').strip()
            ):
                # Старые ссылки с одной категорией по-прежнему означают печать.
                selected_type = FinishedWork.SkinaliType.PRINT
            else:
                selected_type = (
                    requested_type or ALL_FINISHED_WORK_TYPES
                ).strip() or ALL_FINISHED_WORK_TYPES
            valid_types = {ALL_FINISHED_WORK_TYPES} | {
                value for value, _label in FinishedWork.SkinaliType.choices
            }
            if selected_type not in valid_types:
                raise Http404('Неизвестный тип скинали')
            self.selected_skinali_type = selected_type
        return self.selected_skinali_type

    def get_selected_category(self):
        # Категория готовой работы определяется только через связанное изображение каталога.
        if not hasattr(self, 'selected_category'):
            category_slug = (
                self.request.GET.get('category', '').strip()
                if self.get_selected_skinali_type()
                == FinishedWork.SkinaliType.PRINT
                else ''
            )
            self.selected_category = (
                get_object_or_404(Category, slug=category_slug)
                if category_slug else None
            )
        return self.selected_category

    def get_queryset(self):
        queryset = get_finished_work_gallery_queryset()
        selected_skinali_type = self.get_selected_skinali_type()
        if selected_skinali_type != ALL_FINISHED_WORK_TYPES:
            queryset = queryset.filter(skinali_type=selected_skinali_type)
        selected_category = self.get_selected_category()
        if selected_category:
            queryset = queryset.filter(
                catalog_image__cat=selected_category,
            ).distinct()
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        selected_skinali_type = self.get_selected_skinali_type()
        show_categories = (
            selected_skinali_type == FinishedWork.SkinaliType.PRINT
        )
        context['title'] = 'Наши работы'
        context['selected_skinali_type'] = selected_skinali_type
        context['skinali_type_options'] = ({
            'value': ALL_FINISHED_WORK_TYPES,
            'label': 'Все',
            'url': reverse('finished_works'),
        },) + tuple(
            {
                'value': value,
                'label': label,
                'url': (
                    f'{reverse("finished_works")}?'
                    f'{urlencode({"skinali_type": value})}'
                ),
            }
            for value, label in FinishedWork.SkinaliType.choices
        )
        context['show_finished_work_categories'] = show_categories
        context['categories'] = Category.objects.all() if show_categories else ()
        context['selected_category'] = self.get_selected_category()
        if context['selected_category']:
            category_query = urlencode({
                'skinali_type': FinishedWork.SkinaliType.PRINT,
                'category': context['selected_category'].slug,
            })
            context['col_tag'] = f'&{category_query}'
        elif selected_skinali_type != ALL_FINISHED_WORK_TYPES:
            context['col_tag'] = (
                f'&{urlencode({"skinali_type": selected_skinali_type})}'
            )
        else:
            context['col_tag'] = ''
        page_number = context['page_obj'].number
        is_filtered = (
            context['selected_category'] is not None
            or selected_skinali_type != ALL_FINISHED_WORK_TYPES
        )
        canonical_page = 1 if is_filtered else page_number
        page_suffix = (
            f' — страница {canonical_page}'
            if canonical_page > 1 else ''
        )
        breadcrumbs = [
            (SitePage.Code.HOME, reverse('home')),
            (
                SitePage.Code.FINISHED_WORKS,
                reverse('finished_works') if is_filtered else None,
            ),
        ]
        if context['selected_category']:
            breadcrumbs.append((str(context['selected_category']), None))
        elif selected_skinali_type != ALL_FINISHED_WORK_TYPES:
            skinali_type_labels = dict(FinishedWork.SkinaliType.choices)
            breadcrumbs.append(
                (skinali_type_labels[selected_skinali_type], None)
            )
        page_title, meta_description = resolve_site_page_metadata(
            SitePage.Code.FINISHED_WORKS,
            self.request,
            default_page_title=(
                f'Фото скинали из стекла — наши работы{page_suffix} | ОДИУМ'
            ),
            default_meta_description=(
                'Фотографии готовых скинали из стекла и примеры '
                'реализованных кухонных проектов ОДИУМ.'
            ),
            page_number=canonical_page,
        )
        return set_page_metadata(
            context,
            self.request,
            page_title=page_title,
            meta_description=meta_description,
            canonical_path=reverse('finished_works'),
            page_number=canonical_page,
            noindex=is_filtered,
            breadcrumbs=breadcrumbs,
        )


def favorites(request):
    favorite_ids = get_favorite_ids(request)
    # Общая с каталогом модальная карточка использует теги и категории.
    pictures_by_id = with_published_finished_works(
        Pict.objects.published()
        .prefetch_related('tags', 'cat')
    ).in_bulk(favorite_ids)
    valid_ids = [pict_id for pict_id in favorite_ids if pict_id in pictures_by_id]

    if valid_ids != favorite_ids:
        request.session[FAVORITES_SESSION_KEY] = valid_ids

    favorite_pictures = [pictures_by_id[pict_id] for pict_id in reversed(valid_ids)]
    pending_token, pending_count, added_count = get_pending_favorites_import(request, valid_ids)
    context = {
        'title': 'Избранное',
        'favorite_pictures': favorite_pictures,
        'favorite_ids': valid_ids,
        'favorites_count': len(valid_ids),
        'max_favorites': MAX_FAVORITES,
        'favorites_share_url': build_favorites_share_url(valid_ids),
        'favorites_share_unavailable_message': FAVORITES_IMPORT_LIMIT_MESSAGE,
        'pending_favorites_token': pending_token,
        'pending_favorites_count': pending_count,
        'pending_favorites_added_count': added_count,
    }
    set_page_metadata(
        context,
        request,
        page_title='Избранные изображения для скинали | ОДИУМ',
        meta_description='Изображения для скинали, сохранённые в избранном.',
        canonical_path=reverse('favorites'),
        noindex=True,
        breadcrumbs=(
            (SitePage.Code.HOME, reverse('home')),
            ('Избранное', None),
        ),
    )
    return render(request, 'pict/favorites.html', context)


@never_cache
@require_http_methods(['GET', 'POST'])
def favorites_shared(request):
    token = (request.POST if request.method == 'POST' else request.GET).get('data', '')
    try:
        shared_ids = read_favorites_share_token(token)
    except ValueError:
        shared_ids = None

    if request.method == 'POST':
        if shared_ids is None:
            messages.error(request, 'Ссылка на избранное недействительна')
        else:
            favorite_ids = get_favorite_ids(request)
            available_ids = get_published_favorite_ids(shared_ids)
            new_ids = get_new_favorite_ids(favorite_ids, available_ids)
            previously_added_ids = get_pending_added_favorite_ids(request, token)
            clear_pending_favorites_import(request)
            if not available_ids:
                messages.warning(request, 'В подборке нет доступных изображений')
            else:
                free_slots = max(0, MAX_FAVORITES - len(favorite_ids))
                added_ids = new_ids[:free_slots]
                if added_ids:
                    request.session[FAVORITES_SESSION_KEY] = favorite_ids + added_ids
                if len(added_ids) < len(new_ids):
                    request.session[FAVORITES_PENDING_IMPORT_SESSION_KEY] = token
                    request.session[FAVORITES_PENDING_ADDED_SESSION_KEY] = get_new_favorite_ids(
                        [], previously_added_ids + added_ids,
                    )
                    messages.warning(request, FAVORITES_IMPORT_LIMIT_MESSAGE)
                else:
                    messages.success(request, 'Подборка сохранена в избранном')
        if is_ajax_request(request):
            return JsonResponse({'redirect_url': reverse('favorites')})
        return redirect('favorites')

    context = {
        'title': 'Подборка избранных изображений',
        'favorites_share_token': token if shared_ids is not None else '',
        'favorites_import_error': shared_ids is None,
        'favorites_count': len(get_favorite_ids(request)),
    }
    set_page_metadata(
        context,
        request,
        page_title='Подборка избранных изображений | ОДИУМ',
        meta_description='Сохранение подборки изображений в избранное.',
        canonical_path=reverse('favorites'),
        noindex=True,
    )
    response = render(
        request, 'pict/favorites_import.html', context,
        status=400 if shared_ids is None else 200,
    )
    response['Referrer-Policy'] = 'no-referrer'
    return response


@require_POST
def clear_favorites(request):
    request.session[FAVORITES_SESSION_KEY] = []
    messages.success(request, 'Избранное очищено')
    return redirect('skinali')


@require_POST
def toggle_favorite(request, pict_id):
    get_object_or_404(Pict.objects.published(), pk=pict_id)
    favorite_ids = get_favorite_ids(request)
    is_full = False

    if pict_id in favorite_ids:
        favorite_ids.remove(pict_id)
        is_favorite = False
    elif len(favorite_ids) >= MAX_FAVORITES:
        is_favorite = False
        is_full = True
    else:
        favorite_ids.append(pict_id)
        is_favorite = True

    if not is_full:
        request.session[FAVORITES_SESSION_KEY] = favorite_ids
    pending_token, pending_count, added_count = get_pending_favorites_import(request, favorite_ids)
    result = {
        'pict_id': pict_id,
        'is_favorite': is_favorite,
        'favorites_count': len(favorite_ids),
        'favorites_share_url': build_favorites_share_url(favorite_ids),
        'pending_favorites_count': pending_count,
        'pending_favorites_added_count': added_count,
        'has_pending_favorites': bool(pending_token),
    }
    if is_full:
        result.update(code='favorites_full', message=FAVORITES_LIMIT_MESSAGE)
    return JsonResponse(result, status=409 if is_full else 200)


def is_ajax_request(request):
    return request.headers.get('x-requested-with') == 'XMLHttpRequest'


def serialize_form_errors(form):
    return {
        field_name: [error['message'] for error in errors]
        for field_name, errors in form.errors.get_json_data(escape_html=True).items()
    }


def contact_success_response(request):
    if is_ajax_request(request):
        return JsonResponse({
            'ok': True,
            'message': CONTACT_SUCCESS_MESSAGE,
        })

    return render(request, 'pict/contact_form_result.html', {
        'title': 'Заявка отправлена',
        'favorites_count': len(get_favorite_ids(request)),
        'submission_success': True,
        'success_message': CONTACT_SUCCESS_MESSAGE,
        'suppress_callback_dialog': True,
    })


@require_POST
def submit_contact_form(request):
    form_kind = request.POST.get('form_kind', '')
    form_class = CONTACT_FORM_CLASSES.get(form_kind)
    if form_class is None:
        if is_ajax_request(request):
            return JsonResponse({
                'ok': False,
                'errors': {'__all__': ['Не удалось определить тип формы.']},
            }, status=400)
        return HttpResponseBadRequest('Не удалось определить тип формы.')

    form = form_class(request.POST, prefix=form_kind)

    # Для honeypot и подозрительного возраста ответ не отличается от успешного.
    if form.is_suspicious_submission():
        return contact_success_response(request)

    if form.is_valid():
        # Сначала надежно фиксируем заявку; внешняя доставка будет отдельным сервисом.
        with transaction.atomic():
            contact_request = ContactRequest.objects.create(
                request_type=form_kind,
                name=form.cleaned_data['name'],
                phone=form.cleaned_data.get('phone', ''),
                calculation_url=form.cleaned_data.get('calculation_url', ''),
                email=form.cleaned_data.get('email', ''),
                question=form.cleaned_data.get('question', ''),
                comment=form.cleaned_data.get('comment', ''),
                catalog_image=getattr(form, 'catalog_image', None),
                image_number=(
                    form.catalog_image.name
                    if getattr(form, 'catalog_image', None)
                    else None
                ),
            )
            enqueue_contact_request(contact_request)
        return contact_success_response(request)

    if is_ajax_request(request):
        return JsonResponse({
            'ok': False,
            'errors': serialize_form_errors(form),
        }, status=422)

    return render(request, 'pict/contact_form_result.html', {
        'title': 'Отправить заявку',
        'favorites_count': len(get_favorite_ids(request)),
        'submission_form': form,
        'form_kind': form_kind,
        'suppress_callback_dialog': True,
    }, status=422)


def about(request):
    favorite_ids = get_favorite_ids(request)
    context = {
        'title': 'Связаться с нами',
        'favorites_count': len(favorite_ids),
        'question_form': QuestionContactForm(prefix='question'),
        'email_message_form': EmailCommentContactForm(prefix='email_message'),
    }
    page_title, meta_description = resolve_site_page_metadata(
        SitePage.Code.ABOUT,
        request,
        default_page_title='Контакты ОДИУМ — заказать скинали из стекла',
        default_meta_description=(
            'Свяжитесь с ОДИУМ, чтобы заказать скинали из стекла, '
            'задать вопрос или обсудить изображение.'
        ),
    )
    set_page_metadata(
        context,
        request,
        page_title=page_title,
        meta_description=meta_description,
        canonical_path=reverse('about'),
        breadcrumbs=(
            (SitePage.Code.HOME, reverse('home')),
            (SitePage.Code.ABOUT, None),
        ),
    )
    return render(request, 'pict/about.html', context)


def designer(request):
    favorite_ids = get_favorite_ids(request)
    context = {
        'title': 'Услуги дизайнера',
        'favorites_count': len(favorite_ids),
    }
    page_title, meta_description = resolve_site_page_metadata(
        SitePage.Code.DESIGNER,
        request,
        default_page_title='Услуги дизайнера для скинали | ОДИУМ',
        default_meta_description=(
            'Подготовка изображения и индивидуальный дизайн '
            'для скинали из стекла от ОДИУМ.'
        ),
    )
    set_page_metadata(
        context,
        request,
        page_title=page_title,
        meta_description=meta_description,
        canonical_path=reverse('designer'),
        breadcrumbs=(
            (SitePage.Code.HOME, reverse('home')),
            (SitePage.Code.DESIGNER, None),
        ),
    )
    return render(request, 'pict/designer.html', context)


def render_error_page(template_name, *, status, page_title, meta_robots):
    """Рендерит страницу ошибки без context processors и обращений к БД."""
    content = render_to_string(
        template_name,
        {
            'page_title': page_title,
            'meta_robots': meta_robots,
            'site_identity': settings.SITE_IDENTITY,
        },
    )
    return HttpResponse(content, status=status)


def pageNotFound(request, exception):
    return render(
        request,
        'pict/404.html',
        {
            'title': 'Страница не найдена',
            'page_title': 'Страница не найдена | ОДИУМ',
            'meta_robots': 'noindex,follow',
            'favorites_count': len(get_favorite_ids(request)),
        },
        status=404,
    )


def serverError(request):
    return render_error_page(
        'pict/500.html',
        status=500,
        page_title='Ошибка сервера | ОДИУМ',
        meta_robots='noindex,nofollow',
    )

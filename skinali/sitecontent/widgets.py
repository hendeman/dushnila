from django import forms
from django.urls import reverse

from .rich_text import (
    EDITOR_BACKGROUNDS, EDITOR_BARE_LINK_PATTERN, EDITOR_COLORS, EDITOR_FONTS,
    EDITOR_LINE_HEIGHTS, sanitize_article_html,
)


class QuillWidget(forms.Textarea):
    """Переиспользуемый локальный редактор HTML."""

    template_name = 'sitecontent/widgets/quill.html'
    placeholder = 'Напишите текст статьи…'
    upload_url_name = 'admin:sitecontent_article_upload_image'
    dialog_title = ''
    prepare_value = staticmethod(sanitize_article_html)

    class Media:
        css = {'all': (
            'sitecontent/vendor/quill/quill.snow.css',
            'sitecontent/css/article-content.css',
            'sitecontent/css/quill-admin.css',
        )}
        js = ('sitecontent/vendor/quill/quill.js', 'sitecontent/js/quill-editor.js')

    def get_context(self, name, value, attrs):
        context = super().get_context(name, self.prepare_value(value or ''), attrs)
        context['widget']['upload_url'] = reverse(self.upload_url_name) if self.upload_url_name else ''
        context['widget']['placeholder'] = self.placeholder
        context['widget']['dialog_title'] = self.dialog_title
        context['widget']['bare_link_pattern'] = EDITOR_BARE_LINK_PATTERN
        context['widget']['fonts'] = ','.join(EDITOR_FONTS)
        context['widget']['colors'] = ','.join(EDITOR_COLORS)
        context['widget']['backgrounds'] = ','.join(EDITOR_BACKGROUNDS)
        context['widget']['line_heights'] = ','.join(EDITOR_LINE_HEIGHTS)
        return context

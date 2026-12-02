from django.conf import settings
from django.middleware.locale import LocaleMiddleware
from django.utils import translation


class DefaultEnglishLocaleMiddleware(LocaleMiddleware):
    def process_request(self, request):
        language = translation.get_language_from_path(request.path_info)
        if language not in dict(settings.LANGUAGES):
            language = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
        if language not in dict(settings.LANGUAGES):
            language = settings.DEFAULT_UI_LANGUAGE

        translation.activate(language)
        request.LANGUAGE_CODE = language

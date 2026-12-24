from django.conf import settings
from django.views.debug import SafeExceptionReporterFilter


class ErrorFilter(SafeExceptionReporterFilter):
    """DEBUG error pages list local variables. Once codes are really sent, those must stay hidden."""

    def get_traceback_frame_variables(self, request, tb_frame):
        if settings.EMAIL_LIVE or settings.SMS_LIVE:
            return []
        return super().get_traceback_frame_variables(request, tb_frame)

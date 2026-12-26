from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    # One administrator login page for the whole site (the default Django admin login is redirected to it)
    path("admin/login/", RedirectView.as_view(pattern_name="accounts:admin_login", query_string=True)),
    path("admin/", admin.site.urls),
    path("", include("pages.urls")),
    path("accounts/", include("accounts.urls")),
    path("staff/", include("staffportal.urls")),
    path("parking/", include("parking.urls")),
    path("bookings/", include("reservations.urls")),
    path("payments/khalti/", include("khaltipay.urls")),  # Khalti Pay (keep above payments/)
    path("payments/", include("payments.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

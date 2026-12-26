from django.urls import path

from . import views

app_name = "staffportal"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("scanner/", views.scanner, name="scanner"),
    path("lookup/", views.lookup, name="lookup"),
    path("verify/<str:code>/", views.verify, name="verify"),
    path("check-in/<int:pk>/", views.check_in, name="check_in"),
    path("check-out/<int:pk>/", views.check_out, name="check_out"),
    path("collect/<int:pk>/", views.collect_extra, name="collect_extra"),
    path("active/", views.active_vehicles, name="active"),
    path("overstay/", views.overstay_vehicles, name="overstay"),
    path("fines/", views.fines, name="fines"),
    path("fines/<int:pk>/collect/", views.collect_fine, name="collect_fine"),
    path("history/", views.history, name="history"),
    path("notifications/", views.notifications, name="notifications"),
    path("profile/", views.profile, name="profile"),
]

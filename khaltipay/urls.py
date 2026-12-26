from django.urls import path

from . import views

app_name = "khaltipay"

urlpatterns = [
    path("return/", views.khalti_return, name="return"),
    path("result/<str:order_id>/", views.result, name="result"),
    path("<str:reference>/", views.pay_booking, name="pay"),
    path("<str:reference>/fine/", views.pay_fine, name="fine"),
    path("<str:reference>/extend/", views.pay_extension, name="extend"),
]

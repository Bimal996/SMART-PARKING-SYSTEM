from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    # Payment history (must come before the "<reference>/" routes)
    path("history/", views.payment_history, name="history"),

    # eSewa callbacks. These must NOT take a reference, because gateways.py reverses them with no args.
    path("esewa/success/", views.esewa_success, name="esewa_success"),
    path("esewa/failure/", views.esewa_failure, name="esewa_failure"),

    # Fines + extensions paid after the booking
    path("extra/<int:pk>/esewa/", views.extra_esewa, name="extra_esewa"),
    path("verify/<str:transaction_uuid>/", views.verify_payment, name="verify_payment"),

    # Booking payment
    path("<str:reference>/", views.choose_payment, name="choose"),
    path("<str:reference>/esewa/", views.pay_esewa, name="esewa_pay"),
    path("<str:reference>/cash/", views.pay_cash, name="cash_pay"),
    path("<str:reference>/fine/", views.fine_pay, name="fine"),
    path("<str:reference>/extend/", views.extend_booking, name="extend"),

    # PDF booking record (after staff check-out)
    path("<str:reference>/receipt/", views.receipt_pdf, name="receipt_pdf"),
]

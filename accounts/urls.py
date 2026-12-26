from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    # Sign up (no administrator sign up exists)
    path("signup/", views.signup_choice, name="signup"),
    path("signup/user/", views.customer_signup, name="signup_user"),
    path("signup/staff/", views.staff_signup, name="signup_staff"),

    # Login: one chooser + three separate role-checked pages
    path("login/", views.login_choice, name="login"),
    path("user-login/", views.CustomerLoginView.as_view(), name="user_login"),
    path("staff-login/", views.StaffLoginView.as_view(), name="staff_login"),
    path("admin-login/", views.AdminLoginView.as_view(), name="admin_login"),
    path("logout/", LogoutView.as_view(), name="logout"),

    # Dashboards
    path("user-dashboard/", views.user_dashboard, name="user_dashboard"),
    path("staff-dashboard/", views.staff_dashboard, name="staff_dashboard"),
    path("admin-dashboard/", views.admin_dashboard, name="admin_dashboard"),

    # Driver account pages
    path("profile/", views.profile_view, name="profile"),
    path("password/", views.change_password_view, name="change_password"),
    path("vehicles/", views.vehicle_list, name="vehicles"),
    path("vehicles/add/", views.vehicle_save, name="vehicle_add"),
    path("vehicles/<int:pk>/edit/", views.vehicle_save, name="vehicle_edit"),
    path("vehicles/<int:pk>/delete/", views.vehicle_delete, name="vehicle_delete"),
    path("vehicles/<int:pk>/default/", views.vehicle_default, name="vehicle_default"),
]

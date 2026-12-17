from django.contrib import admin
from django.urls import path, include
from django.contrib.auth import views as auth_views
from .health import health_check

urlpatterns = [
    path("healthz/", health_check, name="health_check"),
    path("admin/", admin.site.urls),
    path("accounts/login/", auth_views.LoginView.as_view(template_name="erp/login.html"), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", include("erp.urls")),
    path("api/v1/", include("erp.api.urls")),
]

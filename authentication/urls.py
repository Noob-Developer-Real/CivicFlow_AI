from django.urls import path

from authentication import views

urlpatterns = [
    path("csrf/", views.csrf_token, name="auth-csrf"),
    path("register/", views.register, name="auth-register"),
    path("login/", views.session_login, name="auth-login"),
    path("me/", views.session_me, name="auth-me"),
    path("logout/", views.session_logout, name="auth-logout"),
]
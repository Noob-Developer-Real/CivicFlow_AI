"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from core import views as core_views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/', include('authentication.urls')),
    path('api/analytics/', core_views.public_analytics, name='public-analytics'),
    path('analytics/', core_views.analytics_page, name='analytics-page'),
    path('about/', core_views.about_page, name='about-page'),
    path('', core_views.home, name='home'),
    path('reports/', core_views.reports_page, name='reports-page'),
    path('reports/<uuid:pk>/', core_views.complaint_page, name='complaint-page'),
    path('report/', core_views.report_page, name='report-page'),
    path('login/', core_views.login_page, name='login-page'),
    path('department/login/', core_views.department_login_page, name='department-login-page'),
    path('register/', core_views.register_page, name='register-page'),
    path('logout/', core_views.logout_page, name='logout-page'),
    path('department/', core_views.department_page, name='department-page'),
    path('my-reports/', core_views.my_reports_page, name='my-reports-page'),
    path('activist/inbox/', core_views.activist_inbox, name='activist-inbox'),
    path('department/inbox/', core_views.officer_inbox, name='officer-inbox'),
    path('conversations/<int:pk>/', core_views.conversation_detail, name='conversation-detail'),
    path('activist/application/', core_views.activist_application_page, name='activist-application-page'),
    path('departments/register/', core_views.department_registration_page, name='department-registration-page'),
    path('',include('complaints.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

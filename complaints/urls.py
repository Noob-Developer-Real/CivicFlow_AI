"""
complaint/urls.py
Include this in your project's main urls.py:
    path("", include("complaint.urls"))
"""

from django.urls import path
from complaints import views

urlpatterns = [
    path("api/health/", views.health_check),
    path("api/routing-preview/", views.routing_preview),
    path("api/duplicate-preview/", views.duplicate_preview),
    path("api/departments/available/", views.available_departments),
    path("api/complaints/", views.complaints_collection),
    path("api/complaints/<uuid:pk>/", views.complaint_detail),
    path("api/complaints/<uuid:pk>/vote/", views.vote_complaint),
    path("api/complaints/<uuid:pk>/status/", views.update_status),
    path("api/complaints/<uuid:pk>/confirm-resolution/", views.confirm_resolution),
    path("api/complaints/<uuid:pk>/duplicate-suggestions/", views.duplicate_suggestions),
    path("api/complaints/<uuid:pk>/link-duplicate/", views.link_duplicate),
    path("api/complaints/<uuid:pk>/unlink-duplicate/", views.unlink_duplicate),
    path("api/departments/<slug:slug>/complaints/", views.department_dashboard),
    path("api/complaints/<uuid:pk>/insight/", views.complaint_insight),
    path("api/complaints/<uuid:pk>/comments/", views.complaint_comments),
    path("api/issues/<uuid:pk>/start-conversation/", views.start_activist_conversation),
    path("api/conversations/<int:pk>/messages/", views.send_conversation_message),
    path("api/resolutions/<uuid:pk>/reaction/", views.react_to_resolution),
    path("api/complaints/<uuid:pk>/references/", views.create_issue_reference),
]
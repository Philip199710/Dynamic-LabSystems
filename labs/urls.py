from django.urls import path

from . import views

app_name = "labs"

urlpatterns = [
    path("", views.lab_list, name="list"),
    path("<int:pk>/", views.lab_detail, name="detail"),
    path("device/<int:pk>/<str:action>/", views.device_decide, name="device_decide"),
    path("user/<int:pk>/toggle/", views.user_toggle, name="user_toggle"),
    path("signins/", views.signin_log, name="signins"),
    path("reports/", views.period_report, name="reports"),
    path("reports/pdf/", views.period_report_pdf, name="reports_pdf"),
    path("location/<int:pk>/remove/", views.location_remove, name="location_remove"),
    path("signin/<int:pk>/allow-location/", views.allow_event_location, name="allow_event_location"),
    path("view-lab/", views.view_lab, name="view_lab"),
]

from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("instruments/", views.instrument_list, name="instrument_list"),
    path("instruments/<int:pk>/", views.instrument_detail, name="instrument_detail"),
    path("instruments/<int:pk>/calibrate/", views.calibration_new, name="calibration_new"),
    path("calibrations/<int:pk>/", views.calibration_detail, name="calibration_detail"),
    path("calibrations/<int:pk>/edit/", views.calibration_edit, name="calibration_edit"),
    path("calibrations/<int:pk>/issue/", views.calibration_issue, name="calibration_issue"),
    path("calibrations/<int:pk>/delete/", views.calibration_delete, name="calibration_delete"),
    path("calibrations/<int:pk>/certificate.pdf", views.calibration_pdf, name="calibration_pdf"),
]

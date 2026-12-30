from django.urls import path

from . import views

app_name = "quality"

urlpatterns = [
    path("", views.hub, name="hub"),
    path("qc/", views.qc_list, name="qc_list"),
    path("qc/new/", views.qc_edit, name="qc_new"),
    path("qc/<int:pk>/", views.qc_detail, name="qc_detail"),
    path("qc/<int:pk>/edit/", views.qc_edit, name="qc_edit"),
    path("problems/", views.nc_list, name="nc_list"),
    path("problems/new/", views.nc_edit, name="nc_new"),
    path("problems/<int:pk>/", views.nc_edit, name="nc_edit"),
    path("training/", views.training, name="training"),
    path("training/<int:user_id>/<int:method_id>/", views.training_edit, name="training_edit"),
    path("stock/", views.stock_list, name="stock_list"),
    path("stock/new/", views.stock_edit, name="stock_new"),
    path("stock/<int:pk>/", views.stock_detail, name="stock_detail"),
    path("stock/<int:pk>/edit/", views.stock_edit, name="stock_edit"),
    path("packages/", views.packages, name="packages"),
    path("packages/new/", views.package_edit, name="package_new"),
    path("packages/<int:pk>/edit/", views.package_edit, name="package_edit"),
    path("settings/", views.lab_settings, name="settings"),
    path("report/", views.monthly_report, name="monthly_report"),
    path("report/pdf/", views.report_pdf, name="report_pdf"),
]

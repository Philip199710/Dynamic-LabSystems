from django.urls import path

from . import exports, views

app_name = "samples"

urlpatterns = [
    path("", views.sample_list, name="list"),
    path("export/samples.csv", exports.samples_csv, name="export_samples"),
    path("export/results.csv", exports.results_csv, name="export_results"),
    path("new/", views.sample_create, name="create"),
    path("disposal/", views.disposal_due, name="disposal"),
    path("labels/", views.sample_labels, name="labels"),
    path("<int:pk>/label/", views.sample_label, name="label"),
    path("<int:pk>/", views.sample_detail, name="detail"),
    path("<int:pk>/confirm-intake/", views.sample_confirm_intake, name="confirm_intake"),
    path("<int:pk>/dispose/", views.sample_dispose, name="dispose"),
    path("<int:pk>/delete/", views.sample_delete, name="delete"),
]

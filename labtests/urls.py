from django.urls import path

from . import views

app_name = "labtests"

urlpatterns = [
    path("sample/<int:sample_pk>/assign/", views.assign_test, name="assign"),
    path("sample/<int:sample_pk>/assign-package/", views.assign_package, name="assign_package"),
    path("<int:pk>/result/", views.enter_result, name="enter_result"),
    path("<int:pk>/result/preview/", views.preview_result, name="preview_result"),
    path("my-worklist/", views.my_worklist, name="my_worklist"),
]

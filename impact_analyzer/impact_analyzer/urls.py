from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Impact Analyzer Administration"
admin.site.site_title = "Impact Analyzer Admin"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("analyzer.urls")),
]

handler400 = "analyzer.views.error_400"
handler403 = "analyzer.views.error_403"
handler404 = "analyzer.views.error_404"
handler500 = "analyzer.views.error_500"

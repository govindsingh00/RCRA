from django.urls import path

from . import views

app_name = "analyzer"

urlpatterns = [
    path("", views.landing, name="home"),
    path("about/", views.about, name="about"),
    path("contact/", views.contact, name="contact"),
    path("accounts/login/", views.AnalyzerLoginView.as_view(), name="login"),
    path("accounts/signup/", views.signup, name="signup"),
    path("accounts/logout/", views.logout_view, name="logout"),
    path("analysis/new/", views.new_analysis, name="new_analysis"),
    path("analysis/<int:pk>/progress/", views.progress, name="progress"),
    path("analysis/<int:pk>/status/", views.status, name="status"),
    path("analysis/<int:pk>/", views.result, name="result"),
    path("analysis/<int:pk>/repository/", views.repository, name="repository"),
    path("analysis/<int:pk>/delete/", views.delete_analysis, name="delete"),
    path("history/", views.history, name="history"),
    path("history/compare/", views.compare, name="compare"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/ai-status/", views.ai_status, name="ai_status"),
]

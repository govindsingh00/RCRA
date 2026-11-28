from django.contrib import admin

from .models import (
    Analysis,
    AnalyzedFile,
    AppSettings,
    ContactMessage,
    Dependency,
    DependencyRelationship,
    Recommendation,
    RiskAnalysis,
)


class AnalyzedFileInline(admin.TabularInline):
    model = AnalyzedFile
    extra = 0
    fields = ("file_path", "file_type", "relevance_score", "match_type", "reason")
    readonly_fields = fields


class RecommendationInline(admin.TabularInline):
    model = Recommendation
    extra = 0


class RiskInline(admin.StackedInline):
    model = RiskAnalysis
    extra = 0
    can_delete = False


@admin.register(Analysis)
class AnalysisAdmin(admin.ModelAdmin):
    list_display = ("id", "repository_full_name", "status", "created_at", "completed_at")
    list_filter = ("status", "created_at")
    search_fields = ("repository_url", "repository_name", "old_requirement", "new_requirement")
    readonly_fields = ("created_at", "completed_at")
    inlines = [RiskInline, AnalyzedFileInline, RecommendationInline]


@admin.register(AnalyzedFile)
class AnalyzedFileAdmin(admin.ModelAdmin):
    list_display = ("file_path", "analysis", "file_type", "relevance_score", "match_type")
    list_filter = ("match_type", "file_type")
    search_fields = ("file_path",)


@admin.register(Dependency)
class DependencyAdmin(admin.ModelAdmin):
    list_display = ("name", "analysis", "dependency_type", "relevance", "declared", "imported", "related_file")
    list_filter = ("dependency_type", "relevance", "declared", "imported")
    search_fields = ("name",)


@admin.register(DependencyRelationship)
class DependencyRelationshipAdmin(admin.ModelAdmin):
    list_display = ("source", "relationship_type", "target", "detection_type", "analysis")
    list_filter = ("relationship_type", "detection_type")
    search_fields = ("source", "target")


@admin.register(RiskAnalysis)
class RiskAnalysisAdmin(admin.ModelAdmin):
    list_display = ("analysis", "risk_level", "risk_score", "impact_score", "complexity", "estimated_effort")
    list_filter = ("risk_level", "complexity")


@admin.register(Recommendation)
class RecommendationAdmin(admin.ModelAdmin):
    list_display = ("recommendation", "analysis", "priority", "source_type")
    list_filter = ("priority", "source_type")


@admin.register(AppSettings)
class AppSettingsAdmin(admin.ModelAdmin):
    list_display = ("ollama_enabled", "ollama_url", "ollama_model", "updated_at")


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ("subject", "name", "email", "created_at", "is_read")
    list_filter = ("is_read",)
    search_fields = ("name", "email", "subject", "message")
    list_editable = ("is_read",)

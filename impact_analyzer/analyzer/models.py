from django.conf import settings as django_settings
from django.db import models
from django.urls import reverse


class Analysis(models.Model):
    """One requirement-change analysis of one repository."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    # Ordered progress stages shown to the user while the analysis runs.
    STAGES = [
        "Validating Repository",
        "Retrieving Repository",
        "Scanning Source Files",
        "Analyzing Dependencies",
        "Building Relationships",
        "Calculating Impact",
        "Assessing Risk",
        "Generating Recommendations",
        "Completing Analysis",
    ]

    user = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
                             related_name="analyses")
    repository_url = models.CharField(max_length=300)
    repository_owner = models.CharField(max_length=100, blank=True)
    repository_name = models.CharField(max_length=150, blank=True)
    old_requirement = models.TextField()
    new_requirement = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    current_stage = models.PositiveSmallIntegerField(default=0)
    stage_detail = models.CharField(max_length=255, blank=True)
    error_code = models.CharField(max_length=50, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    result_summary = models.TextField(blank=True)
    # Repository scan summary, requirement analysis, graph and AI status (JSON).
    analysis_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "analyses"

    def __str__(self):
        return f"{self.repository_full_name} — {self.get_status_display()}"

    @property
    def repository_full_name(self):
        if self.repository_owner and self.repository_name:
            return f"{self.repository_owner}/{self.repository_name}"
        return self.repository_name or self.repository_url

    @property
    def is_finished(self):
        return self.status in (self.Status.COMPLETED, self.Status.FAILED)

    @property
    def progress_percent(self):
        if self.status == self.Status.COMPLETED:
            return 100
        return int(self.current_stage / len(self.STAGES) * 100)

    def get_absolute_url(self):
        return reverse("analyzer:result", args=[self.pk])


class AnalyzedFile(models.Model):
    """A repository file identified as potentially affected by the change."""

    class MatchType(models.TextChoices):
        DIRECT = "direct", "Direct Match"
        CONTEXTUAL = "contextual", "Contextual Match"

    analysis = models.ForeignKey(Analysis, on_delete=models.CASCADE, related_name="files")
    file_path = models.CharField(max_length=500)
    file_type = models.CharField(max_length=40, help_text="Detected language or file category")
    relevance_score = models.PositiveSmallIntegerField(default=0)
    match_type = models.CharField(max_length=20, choices=MatchType.choices)
    reason = models.TextField()
    # Individual scoring signals: [{"signal": ..., "points": ..., "detail": ...}]
    evidence = models.JSONField(default=list, blank=True)
    relationships = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-relevance_score", "file_path"]
        constraints = [
            models.UniqueConstraint(fields=["analysis", "file_path"], name="unique_file_per_analysis"),
            models.CheckConstraint(condition=models.Q(relevance_score__lte=100), name="file_score_max_100"),
        ]
        indexes = [models.Index(fields=["analysis", "-relevance_score"])]

    def __str__(self):
        return f"{self.file_path} ({self.relevance_score})"

    @property
    def impact_level(self):
        from .services.impact_analyzer import classify_score

        return classify_score(self.relevance_score)


class Dependency(models.Model):
    """A package/library detected in a dependency manifest or import statement."""

    class DependencyType(models.TextChoices):
        PYTHON = "python", "Python package"
        NPM = "npm", "npm package"
        MAVEN = "maven", "Maven artifact"
        COMPOSER = "composer", "Composer package"
        JAVA = "java", "Java import"
        PHP = "php", "PHP import"
        OTHER = "other", "Other"

    class Relevance(models.TextChoices):
        DIRECT = "direct", "Directly relevant"
        INDIRECT = "indirect", "Indirectly relevant"
        NONE = "none", "Not relevant"

    analysis = models.ForeignKey(Analysis, on_delete=models.CASCADE, related_name="dependencies")
    name = models.CharField(max_length=200)
    dependency_type = models.CharField(max_length=20, choices=DependencyType.choices)
    version = models.CharField(max_length=100, blank=True)
    related_file = models.CharField(max_length=500, blank=True, help_text="Manifest that declares it, if any")
    declared = models.BooleanField(default=False)
    imported = models.BooleanField(default=False)
    used_in_files = models.JSONField(default=list, blank=True)
    relevance = models.CharField(max_length=20, choices=Relevance.choices, default=Relevance.NONE, db_index=True)

    class Meta:
        ordering = ["relevance", "name"]
        verbose_name_plural = "dependencies"
        constraints = [
            models.UniqueConstraint(fields=["analysis", "name", "dependency_type"], name="unique_dependency_per_analysis"),
        ]

    def __str__(self):
        return self.name


class DependencyRelationship(models.Model):
    """An edge between two nodes (files, packages or technologies)."""

    class DetectionType(models.TextChoices):
        DETECTED = "detected", "Detected"
        INFERRED = "inferred", "Inferred"

    analysis = models.ForeignKey(Analysis, on_delete=models.CASCADE, related_name="relationships")
    source = models.CharField(max_length=500)
    target = models.CharField(max_length=500)
    relationship_type = models.CharField(max_length=40)
    detection_type = models.CharField(max_length=20, choices=DetectionType.choices)
    detail = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["analysis", "source", "target", "relationship_type"], name="unique_relationship_per_analysis"
            ),
        ]

    def __str__(self):
        return f"{self.source} -[{self.relationship_type}]-> {self.target}"


class RiskAnalysis(models.Model):
    """Rule-based risk assessment plus the optional AI-assisted assessment."""

    analysis = models.OneToOneField(Analysis, on_delete=models.CASCADE, related_name="risk")
    risk_level = models.CharField(max_length=20)
    risk_score = models.PositiveSmallIntegerField(default=0)
    impact_score = models.PositiveSmallIntegerField(default=0)
    complexity = models.CharField(max_length=20)
    estimated_effort = models.CharField(max_length=100)
    summary = models.TextField()
    factors = models.JSONField(default=list, blank=True)
    potential_failures = models.JSONField(default=list, blank=True)
    testing_requirements = models.JSONField(default=list, blank=True)
    ai_assessment = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name_plural = "risk analyses"
        constraints = [
            models.CheckConstraint(condition=models.Q(impact_score__lte=100), name="impact_score_max_100"),
            models.CheckConstraint(condition=models.Q(risk_score__lte=100), name="risk_score_max_100"),
        ]

    def __str__(self):
        return f"{self.risk_level} risk ({self.impact_score})"


class Recommendation(models.Model):
    class Priority(models.TextChoices):
        HIGH = "high", "High"
        MEDIUM = "medium", "Medium"
        LOW = "low", "Low"

    class SourceType(models.TextChoices):
        RULE = "rule", "Rule-Based"
        AI = "ai", "AI-Assisted"

    analysis = models.ForeignKey(Analysis, on_delete=models.CASCADE, related_name="recommendations")
    recommendation = models.TextField()
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    source_type = models.CharField(max_length=10, choices=SourceType.choices, default=SourceType.RULE)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["source_type", "order", "id"]

    def __str__(self):
        return self.recommendation[:60]


class AppSettings(models.Model):
    """Singleton row holding the optional Ollama configuration."""

    ollama_enabled = models.BooleanField(default=True)
    ollama_url = models.URLField(max_length=200)
    ollama_model = models.CharField(max_length=100)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "application settings"
        verbose_name_plural = "application settings"

    def __str__(self):
        return "Application settings"

    @classmethod
    def load(cls):
        from django.conf import settings

        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create(
                ollama_enabled=settings.OLLAMA["ENABLED"],
                ollama_url=settings.OLLAMA["URL"],
                ollama_model=settings.OLLAMA["MODEL"],
            )
        return obj


class ContactMessage(models.Model):
    """Message sent from the public Contact Us page (read it in the admin)."""

    name = models.CharField(max_length=100)
    email = models.EmailField()
    subject = models.CharField(max_length=150)
    message = models.TextField(max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.subject} — {self.name}"

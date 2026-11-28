class AnalyzerError(Exception):
    """An expected, user-presentable failure. ``code`` selects the error page shown."""

    TITLES = {
        "invalid_url": "Invalid repository URL",
        "inaccessible": "Repository not accessible",
        "too_large": "Repository too large",
        "unsupported_format": "Unsupported repository format",
        "empty_requirements": "Empty requirements",
        "network_error": "Network problem",
        "rate_limited": "GitHub rate limit reached",
        "analysis_failure": "Analysis failed",
        "ai_unavailable": "AI unavailable",
        "interrupted": "Analysis interrupted",
    }

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code if code in self.TITLES else "analysis_failure"
        self.message = message

    @property
    def title(self):
        return self.TITLES[self.code]


class RepositoryError(AnalyzerError):
    pass

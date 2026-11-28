from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .forms import AnalysisForm, ContactForm, LoginForm, SettingsForm, SignupForm
from .models import Analysis, AppSettings
from .services.ai_analyzer import check_status
from .services.errors import AnalyzerError
from .services.github_service import list_demo_repositories
from .services.pipeline import start_analysis

STALE_AFTER = timedelta(minutes=15)


def _mark_if_stale(analysis):
    """A run interrupted by a server restart would otherwise stay 'running' forever."""
    if not analysis.is_finished and timezone.now() - analysis.updated_at > STALE_AFTER:
        analysis.status = Analysis.Status.FAILED
        analysis.error_code = "interrupted"
        analysis.error_message = "The analysis stopped unexpectedly (for example the server was restarted). Please run it again."
        analysis.completed_at = timezone.now()
        analysis.save()


def _user_analyses(request):
    """Developers only see their own analyses; superusers see everything."""
    qs = Analysis.objects.all()
    return qs if request.user.is_superuser else qs.filter(user=request.user)


# Figures below come from real runs of this analyzer (see SAMPLE_TEST_DATA.md).
LANDING_EXAMPLES = [
    ("pay", "demo://college-payment-demo", "Very High (86)", 72, 12,
     [("app/payment.py", 80), ("frontend/src/components/checkout.jsx", 70), ("frontend/package.json", 55),
      ("requirements.txt", 55), ("app/orders.py", 40), ("app/webhook.py", 40)]),
    ("tpl", "github.com/pallets/flask", "High (61)", 75, 21,
     [("src/flask/templating.py", 70), ("src/flask/sansio/scaffold.py", 70), ("src/flask/debughelpers.py", 70),
      ("pyproject.toml", 55), ("tests/test_blueprints.py", 55), ("examples/celery/requirements.txt", 55)]),
    ("http", "github.com/psf/requests", "High (70)", 80, 30,
     [("tests/test_requests.py", 75), ("src/requests/__init__.py", 70), ("src/requests/adapters.py", 70),
      ("src/requests/exceptions.py", 70), ("src/requests/models.py", 70), ("src/requests/utils.py", 70)]),
]

LANDING_FAQS = [
    ("Do I need to upload my code?", "No. You paste a public GitHub URL; the analyzer downloads a temporary copy, reads it and deletes it afterwards."),
    ("Is the repository code executed?", "Never. The analyzer only reads files as text (Python is parsed with the ast module). No scripts, installs or builds are run."),
    ("Which languages are supported?", "Python, JavaScript, TypeScript, JSX/TSX, Java, PHP, HTML, CSS/SCSS and SQL, plus manifests such as requirements.txt, package.json, pyproject.toml, pom.xml and composer.json."),
    ("How accurate are the scores?", "They are heuristic estimates built from visible evidence. Each file shows why it was flagged, so you can judge the result yourself."),
    ("Do I need AI or an API key?", "No. The rule-based analysis always works. If Ollama is installed locally, it adds clearly labelled AI suggestions."),
    ("Can I try it without internet?", "Yes. Use the bundled demo repository (demo://college-payment-demo) on the New Analysis page."),
]


@require_GET
def landing(request):
    return render(request, "analyzer/landing.html", {
        "stages": Analysis.STAGES,
        "examples": LANDING_EXAMPLES,
        "weights": [("Direct dependency match", 40), ("Filename match", 20), ("Code keyword match", 15),
                    ("Imports / imported by an affected module", 15), ("API relationship", 10)],
        "risk_factors": ["Affected files", "Affected modules", "Direct dependencies", "Indirect dependencies",
                         "External services", "Database", "Webhooks", "Frontend & backend", "Test coverage", "Relationships"],
        "stack": ["Python", "Django 5", "SQLite", "Tailwind CSS", "vis-network", "Python AST", "Git", "Ollama (optional)"],
        "faqs": LANDING_FAQS,
        "analyses_count": Analysis.objects.filter(status=Analysis.Status.COMPLETED).count(),
    })


@require_GET
def about(request):
    return render(request, "analyzer/about.html", {
        "modules": [
            ("Repository retrieval", "Validates GitHub URLs, shallow-clones or downloads the archive safely into a temporary folder."),
            ("Repository scanner", "Detects languages, source, test, config, dependency, sensitive and binary files."),
            ("Code extractor", "Python AST plus patterns for JS/TS, Java, PHP, HTML and CSS: imports, classes, functions, routes, API calls."),
            ("Dependency analyzer", "Parses 8 manifest formats and builds the internal import and API relationship graph."),
            ("Requirement analyzer", "Normalises both requirements, detects technologies, change type and search terms."),
            ("Impact analyzer", "Scores each file 0–100 from de-duplicated, explainable evidence."),
            ("Risk analyzer", "Rule-based risk level, complexity, effort, failure points and testing needs."),
            ("AI assistant (optional)", "Sends a small, redacted summary to a local Ollama model for extra suggestions."),
            ("Dashboard & history", "Results, dependency graph, history search, comparison and per-developer accounts."),
        ],
        "stack": [("Backend", "Python 3, Django 5.2"), ("Database", "SQLite via Django ORM"),
                  ("Frontend", "Django templates, Tailwind CSS, vanilla JavaScript"), ("Graph", "vis-network"),
                  ("Analysis", "Python ast, regular expressions, Git"), ("AI (optional)", "Ollama, local LLM"),
                  ("Auth", "Django authentication (login, signup, sessions)")],
    })


@require_http_methods(["GET", "POST"])
def contact(request):
    initial = {}
    if request.user.is_authenticated:
        initial = {"name": request.user.get_full_name() or request.user.username, "email": request.user.email}
    form = ContactForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Thank you! Your message has been received. We will get back to you soon.")
        return redirect("analyzer:contact")
    return render(request, "analyzer/contact.html", {"form": form})


class AnalyzerLoginView(LoginView):
    template_name = "analyzer/auth/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        messages.success(self.request, f"Welcome back, {form.get_user().username}!")
        return super().form_valid(form)


@require_http_methods(["GET", "POST"])
def signup(request):
    if request.user.is_authenticated:
        return redirect("analyzer:new_analysis")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, f"Account created. Welcome, {user.username}! Start your first analysis below.")
        return redirect("analyzer:new_analysis")
    return render(request, "analyzer/auth/signup.html", {"form": form})


@require_POST
def logout_view(request):
    logout(request)
    messages.success(request, "You have been logged out.")
    return redirect("analyzer:home")


@login_required
@require_http_methods(["GET", "POST"])
def new_analysis(request):
    initial = {}
    if request.GET.get("rerun"):
        prev = _user_analyses(request).filter(pk=request.GET["rerun"]).first()
        if prev:
            initial = {"repository_url": prev.repository_url, "old_requirement": prev.old_requirement,
                       "new_requirement": prev.new_requirement}
    form = AnalysisForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        ref = form.repository_ref
        analysis = Analysis.objects.create(
            user=request.user, repository_url=form.cleaned_data["repository_url"], repository_owner=ref.owner, repository_name=ref.name,
            old_requirement=form.cleaned_data["old_requirement"], new_requirement=form.cleaned_data["new_requirement"],
        )
        start_analysis(analysis)
        return redirect("analyzer:progress", pk=analysis.pk)
    recent = _user_analyses(request).filter(status=Analysis.Status.COMPLETED).select_related("risk")[:4]
    return render(request, "analyzer/new_analysis.html", {
        "form": form, "demo_repositories": list_demo_repositories(), "recent": recent,
        "examples": [
            ("Use Razorpay for payment processing.", "Replace Razorpay with Stripe."),
            ("Use MySQL as the database.", "Replace MySQL with PostgreSQL."),
            ("Use Bootstrap for frontend styling.", "Replace Bootstrap with Tailwind CSS."),
            ("Use Flask for the backend.", "Migrate the backend from Flask to Django."),
        ],
    })


@login_required
@require_GET
def progress(request, pk):
    analysis = get_object_or_404(_user_analyses(request), pk=pk)
    _mark_if_stale(analysis)
    if analysis.status == Analysis.Status.COMPLETED:
        return redirect("analyzer:result", pk=pk)
    if analysis.status == Analysis.Status.FAILED:
        return _analysis_error(request, analysis)
    return render(request, "analyzer/analyze.html", {"analysis": analysis, "stages": Analysis.STAGES})


@login_required
@require_GET
def status(request, pk):
    analysis = get_object_or_404(_user_analyses(request), pk=pk)
    _mark_if_stale(analysis)
    return JsonResponse({
        "status": analysis.status, "stage": analysis.current_stage, "total_stages": len(Analysis.STAGES),
        "stage_name": Analysis.STAGES[min(analysis.current_stage, len(Analysis.STAGES) - 1)],
        "detail": analysis.stage_detail, "percent": analysis.progress_percent,
        "error_title": AnalyzerError.TITLES.get(analysis.error_code, "") if analysis.error_code else "",
        "error_message": analysis.error_message, "result_url": analysis.get_absolute_url(),
    })


def _analysis_error(request, analysis):
    code = analysis.error_code or "analysis_failure"
    return render(request, "analyzer/error.html", {
        "title": AnalyzerError.TITLES.get(code, "Analysis failed"), "message": analysis.error_message,
        "code": code, "analysis": analysis,
    }, status=200)


def _completed_or_redirect(request, pk):
    analysis = get_object_or_404(_user_analyses(request).select_related("risk"), pk=pk)
    _mark_if_stale(analysis)
    if analysis.status == Analysis.Status.FAILED:
        return analysis, _analysis_error(request, analysis)
    if analysis.status != Analysis.Status.COMPLETED:
        return analysis, redirect("analyzer:progress", pk=pk)
    return analysis, None


@login_required
@require_GET
def result(request, pk):
    analysis, response = _completed_or_redirect(request, pk)
    if response:
        return response
    meta = analysis.analysis_metadata or {}
    deps = list(analysis.dependencies.all())
    files = list(analysis.files.all())
    return render(request, "analyzer/result.html", {
        "analysis": analysis, "risk": getattr(analysis, "risk", None), "meta": meta,
        "files": files,
        "direct_deps": [d for d in deps if d.relevance == "direct"],
        "indirect_deps": [d for d in deps if d.relevance == "indirect"],
        "other_deps": [d for d in deps if d.relevance == "none"],
        "rule_recs": analysis.recommendations.filter(source_type="rule"),
        "ai_recs": analysis.recommendations.filter(source_type="ai"),
        "ai": meta.get("ai", {}), "req": meta.get("requirements", {}), "scan": meta.get("scan", {}),
        "graph": meta.get("graph", {"nodes": [], "edges": []}),
        "relationships": analysis.relationships.exclude(relationship_type="declares")[:200],
        "direct_count": sum(1 for f in files if f.match_type == "direct"),
    })


@login_required
@require_GET
def repository(request, pk):
    analysis, response = _completed_or_redirect(request, pk)
    if response:
        return response
    meta = analysis.analysis_metadata or {}
    return render(request, "analyzer/repository.html", {
        "analysis": analysis, "meta": meta, "scan": meta.get("scan", {}), "repo": meta.get("repository", {}),
        "dependencies": analysis.dependencies.all(),
    })


@login_required
@require_GET
def history(request):
    qs = _user_analyses(request).select_related("risk")
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(repository_url__icontains=q) | Q(old_requirement__icontains=q) | Q(new_requirement__icontains=q))
    page = Paginator(qs, 10).get_page(request.GET.get("page"))
    return render(request, "analyzer/history.html", {"page": page, "q": q})


@login_required
@require_GET
def compare(request):
    ids = request.GET.getlist("ids")[:2]
    items = list(_user_analyses(request).select_related("risk").filter(pk__in=[i for i in ids if i.isdigit()], status="completed"))
    if len(items) != 2:
        messages.error(request, "Select exactly two completed analyses to compare.")
        return redirect("analyzer:history")
    a, b = sorted(items, key=lambda x: x.created_at)
    fa = {f.file_path: f.relevance_score for f in a.files.all()}
    fb = {f.file_path: f.relevance_score for f in b.files.all()}
    rows = [{"path": p, "a": fa.get(p), "b": fb.get(p)} for p in sorted(set(fa) | set(fb), key=lambda p: -max(fa.get(p, 0), fb.get(p, 0)))]
    return render(request, "analyzer/compare.html", {"a": a, "b": b, "rows": rows[:100]})


@login_required
@require_POST
def delete_analysis(request, pk):
    analysis = get_object_or_404(_user_analyses(request), pk=pk)
    if not analysis.is_finished:
        messages.error(request, "A running analysis cannot be deleted.")
    else:
        analysis.delete()
        messages.success(request, "Analysis deleted.")
    return redirect("analyzer:history")


@login_required
@require_http_methods(["GET", "POST"])
def settings_view(request):
    obj = AppSettings.load()
    form = SettingsForm(request.POST or None, instance=obj)
    status_info = None
    if request.method == "POST":
        if form.is_valid():
            form.save()
            if "test_connection" in request.POST:
                status_info = check_status(obj.ollama_url, obj.ollama_model)
                (messages.success if status_info["available"] and status_info["model_available"] else messages.warning)(
                    request, status_info["message"])
            else:
                messages.success(request, "Settings saved.")
            return redirect("analyzer:settings")
    return render(request, "analyzer/settings.html", {"form": form, "settings_obj": obj})


@login_required
@require_GET
def ai_status(request):
    obj = AppSettings.load()
    if not obj.ollama_enabled:
        return JsonResponse({"available": False, "model_available": False, "models": [], "enabled": False,
                             "message": "AI assistance is disabled. Rule-based analysis will be used."})
    data = check_status(obj.ollama_url, obj.ollama_model)
    data["enabled"] = True
    return JsonResponse(data)


def _error(request, status_code, title, message):
    return render(request, "analyzer/error.html", {"title": title, "message": message, "code": str(status_code)}, status=status_code)


def error_400(request, exception=None):
    return _error(request, 400, "Bad request", "The request could not be understood.")


def error_403(request, exception=None):
    return _error(request, 403, "Request blocked", "The request was blocked (for example an expired form). Reload the page and try again.")


def error_404(request, exception=None):
    return _error(request, 404, "Page not found", "The page or analysis you are looking for does not exist.")


def error_500(request):
    return _error(request, 500, "Something went wrong", "An unexpected error occurred. Please try again.")


def csrf_failure(request, reason=""):
    return error_403(request)

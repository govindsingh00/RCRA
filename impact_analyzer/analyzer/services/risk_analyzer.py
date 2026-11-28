"""
Rule-based risk assessment. Each factor contributes transparent points; the
total (max 110) is scaled to 0-100. Complexity and effort are heuristics.
"""
import re
from dataclasses import dataclass, field

from .impact_analyzer import classify_score
from .requirement_analyzer import EXTERNAL_SERVICE_CATEGORIES

DB_PATH_RE = re.compile(r"(^|/)(models?|migrations?|schema|entities|entity|db|database|repositor(y|ies))(/|\.|$)", re.I)
MAX_RAW = 110


@dataclass
class RiskResult:
    risk_score: int
    risk_level: str
    impact_score: int
    complexity: str
    estimated_effort: str
    effort_hours: tuple
    summary: str
    factors: list = field(default_factory=list)
    flags: dict = field(default_factory=dict)
    potential_failures: list = field(default_factory=list)
    testing_requirements: list = field(default_factory=list)


def _module_of(path):
    return path.rsplit("/", 1)[0] if "/" in path else "(root)"


def assess_risk(impact, req, scan, graph):
    files = [f for f in impact.files if not f.is_dependency_file]
    all_files = impact.files
    categories = set(req.categories)
    direct = [f for f in files if "dependency" in f.evidence]
    indirect = [f for f in files if "imports_affected" in f.evidence or ("api" in f.evidence and not f.is_direct)]
    modules = {_module_of(f.path) for f in files}
    affected_paths = {f.path for f in all_files}
    rel_count = sum(1 for e in graph.internal_edges if e.source in affected_paths and e.target in affected_paths)
    rel_count += sum(len(r.used_in) for r in impact.target_dependencies)

    flags = {
        "external_service": bool(categories & EXTERNAL_SERVICE_CATEGORIES) and bool(all_files),
        "database": bool(categories & {"database", "orm"}) or any(DB_PATH_RE.search(f.path) for f in files),
        "webhook": any("webhook" in f.path.lower() or "webhook" in f.reason().lower() for f in files)
        or any(sf.content and "webhook" in sf.content.lower() for sf in scan.files if sf.path in affected_paths),
        "frontend": any(f.is_frontend for f in files),
        "backend": any(not f.is_frontend and not f.is_test for f in files),
    }
    test_files = [sf for sf in scan.files if sf.is_test]
    tests_touching = {f.path for f in files if f.is_test}
    tests_touching |= {e.source for e in graph.internal_edges if e.target in affected_paths and e.source in {t.path for t in test_files}}
    flags["tests_cover_affected"] = bool(tests_touching)
    flags["has_tests"] = bool(test_files)

    if not files:
        flags = {k: False for k in flags} | {"has_tests": bool(test_files)}

    factors = []

    def factor(name, value, points, maximum, explanation):
        factors.append({"name": name, "value": value, "points": round(points, 1), "max": maximum, "explanation": explanation})

    factor("Affected files", len(files), min(20, len(files) * 2.5), 20, "2.5 points per affected source file")
    factor("Affected modules", len(modules), min(10, len(modules) * 2.5), 10, "2.5 points per affected directory")
    factor("Direct dependencies", len(direct), min(15, len(direct) * 5), 15, "5 points per file importing a target package")
    factor("Indirect dependencies", len(indirect), min(10, len(indirect) * 2.5), 10, "2.5 points per file affected via imports/API")
    factor("External service involvement", "Yes" if flags["external_service"] else "No", 10 if flags["external_service"] else 0, 10,
           "Third-party service (payment, email, cloud, auth...) involved")
    factor("Database involvement", "Yes" if flags["database"] else "No", 10 if flags["database"] else 0, 10,
           "Database technology or model/migration files affected")
    factor("Webhook involvement", "Yes" if flags["webhook"] else "No", 8 if flags["webhook"] else 0, 8, "Webhook handling affected")
    factor("Frontend involvement", "Yes" if flags["frontend"] else "No", 5 if flags["frontend"] else 0, 5, "Frontend files affected")
    factor("Backend involvement", "Yes" if flags["backend"] else "No", 5 if flags["backend"] else 0, 5, "Backend files affected")
    if not files:
        test_points, test_text = 0, "No affected files"
    elif flags["tests_cover_affected"]:
        test_points, test_text = 0, f"{len(tests_touching)} test file(s) relate to affected code"
    elif flags["has_tests"]:
        test_points, test_text = 5, "Tests exist but none relate to affected code"
    else:
        test_points, test_text = 10, "No test files found in repository"
    factor("Test coverage", test_text, test_points, 10, "Missing tests increase regression risk")
    factor("Relationships", rel_count, min(7, rel_count), 7, "1 point per detected relationship among affected files")

    raw = sum(f["points"] for f in factors)
    risk_score = min(100, round(raw * 100 / MAX_RAW))
    risk_level = classify_score(risk_score)

    layers = sum(1 for k in ("frontend", "backend", "database") if flags[k])
    cx_points = len(files) + 2 * len(modules) + 3 * layers + (3 if flags["database"] else 0) + (2 if flags["external_service"] else 0)
    complexity = "Low" if cx_points < 8 else "Moderate" if cx_points < 16 else "High" if cx_points < 28 else "Very High"
    if not files:
        complexity = "Low"

    hours = sum(4 if f.score >= 60 else 2.5 if f.score >= 40 else 1.5 for f in files)
    if files:
        hours += 2 * layers + (2 if flags["tests_cover_affected"] else 4) + (4 if flags["external_service"] else 0) + (3 if flags["database"] else 0)
    low, high = round(hours * 0.75), round(hours * 1.4)
    if not files:
        effort = "Under 2 hours (no affected files detected)"
    else:
        effort = f"About {low}–{high} hours (~{max(0.5, round(low / 8 * 2) / 2)}–{max(0.5, round(high / 8 * 2) / 2)} person-days)"

    tech_from = ", ".join(t["name"] for t in req.removed) or ", ".join(t["name"] for t in req.target_technologies)
    tech_to = ", ".join(t["name"] for t in req.added)
    if files:
        summary = (
            f"{len(files)} source file(s) across {len(modules)} module(s) are potentially affected"
            + (f" by moving from {tech_from} to {tech_to}" if tech_from and tech_to else "")
            + f". {len(direct)} file(s) depend directly on the affected technology and {len(indirect)} are affected indirectly. "
            + f"Rule-based risk is {risk_level} ({risk_score}/100) with {complexity.lower()} complexity."
        )
    else:
        summary = "No files in the repository matched the requirement change. Risk is minimal based on the detected evidence."

    failures, testing = _failures_and_tests(flags, req, files, impact)
    return RiskResult(
        risk_score=risk_score, risk_level=risk_level, impact_score=impact.overall_score, complexity=complexity,
        estimated_effort=effort, effort_hours=(low, high), summary=summary, factors=factors, flags=flags,
        potential_failures=failures, testing_requirements=testing,
    )


def _failures_and_tests(flags, req, files, impact):
    if not files:
        return [], ["Confirm the requirement wording and repository are correct; no affected code was found."]
    cats = set(req.categories)
    removed = ", ".join(t["name"] for t in req.removed) or "the current technology"
    added = ", ".join(t["name"] for t in req.added) or "the new technology"
    failures, tests = [], []
    if "payment" in cats:
        failures.append("Payment creation, capture or verification may fail if request/response formats differ between providers.")
        tests.append("End-to-end test of the full payment flow (create order, pay, verify, failure and refund cases) in the provider's test mode.")
    if flags["webhook"]:
        failures.append("Webhook signature verification and event payload structure will differ; unverified or missed events are possible.")
        tests.append("Replay sample webhook events (success, failure, duplicate) and verify signature validation.")
    if flags["database"]:
        failures.append("Data migration problems: SQL dialect differences, data types, constraints, indexes and connection settings.")
        tests.append("Run migrations against a copy of production data and compare record counts and key queries.")
    if "css" in cats:
        failures.append("Layout and component class names differ; pages may render incorrectly until every template is updated.")
        tests.append("Visual check of every page at mobile, tablet and desktop widths.")
    if "backend" in cats:
        failures.append("Routing, middleware, request handling and configuration differ between backend frameworks.")
        tests.append("Run API/endpoint tests for every route and compare responses before and after the migration.")
    if "auth" in cats:
        failures.append("Existing user sessions or tokens may become invalid; users could be locked out.")
        tests.append("Test login, logout, registration, password reset and permission checks.")
    if flags["external_service"]:
        failures.append(f"Missing or misconfigured credentials/API keys for {added} in each environment.")
        tests.append(f"Verify configuration of {added} credentials through environment variables in every environment.")
    if any("imports_affected" in f.evidence for f in files):
        failures.append(f"Modules that import code using {removed} may break if function names or signatures change.")
        tests.append("Run unit tests for modules that import the affected modules.")
    if flags["frontend"]:
        failures.append("Frontend scripts calling affected APIs or SDKs may break at runtime.")
        tests.append("Browser test of affected user interface flows; check the console for errors.")
    if not flags["tests_cover_affected"]:
        failures.append("No tests relate to the affected code, so regressions may go unnoticed.")
        tests.append("Write tests for the affected modules before changing them (safety net).")
    tests.append("Run the complete existing automated test suite after the change.")
    return failures, tests


def rule_based_recommendations(impact, risk, req):
    """Return [(text, priority)] generated from detected evidence."""
    recs = []
    files = [f for f in impact.files if not f.is_dependency_file]
    removed = [t["name"] for t in req.removed] or [t["name"] for t in req.target_technologies]
    added = [t["name"] for t in req.added]
    if not impact.files:
        return [
            ("No affected files were detected. Check that the requirement names the technology used in this repository.", "medium"),
            ("If the change introduces something new, plan where it will be added (new module, settings, dependency manifest).", "low"),
        ]
    if files:
        top = files[0]
        recs.append((f"Start with '{top.path}' (impact score {top.score}); it is the strongest integration point for this change.", "high"))
    direct = [f.path for f in files if "dependency" in f.evidence]
    if direct and removed:
        target = f" with {', '.join(added)}" if added else ""
        recs.append((f"Replace {', '.join(removed)} usage{target} in: {', '.join(direct[:6])}{' …' if len(direct) > 6 else ''}.", "high"))
    manifests = [f.path for f in impact.files if f.is_dependency_file]
    if manifests:
        pk_new = ", ".join(t["packages"][0] for t in req.added if t.get("packages")) if req.added else ""
        recs.append((f"Update dependency manifest(s) {', '.join(manifests)}: remove {', '.join(r.name for r in impact.target_dependencies[:4]) or 'old packages'}"
                     + (f" and add {pk_new}" if pk_new else "") + ".", "high"))
    indirect = [f.path for f in files if "imports_affected" in f.evidence]
    if indirect:
        recs.append((f"Review dependent modules that import affected code: {', '.join(indirect[:6])}.", "medium"))
    if risk.flags.get("webhook"):
        recs.append(("Re-implement webhook endpoints and signature verification for the new provider/technology.", "high"))
    if risk.flags.get("database"):
        recs.append(("Back up the database and plan a data migration; update models, migrations and connection settings.", "high"))
    if risk.flags.get("frontend"):
        fe = [f.path for f in files if f.is_frontend]
        recs.append((f"Update frontend code that calls affected APIs or SDKs: {', '.join(fe[:5])}.", "medium"))
    if risk.flags.get("external_service"):
        recs.append(("Store credentials for the new service in environment variables (never commit keys) and update .env.example.", "medium"))
    if not risk.flags.get("tests_cover_affected"):
        recs.append(("Add automated tests around the affected modules before refactoring them.", "high"))
    else:
        recs.append(("Update the existing tests that cover the affected modules.", "medium"))
    for rec in impact.new_dependencies_present[:3]:
        recs.append((f"The new technology's package '{rec.name}' is already present; reuse or extend the existing integration.", "low"))
    recs.append(("Update documentation (README, setup guides) to reflect the new requirement.", "low"))
    return recs

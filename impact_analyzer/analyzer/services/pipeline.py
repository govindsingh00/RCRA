"""Orchestrates one analysis run and stores the results (runs in a background thread)."""
import logging
import threading

from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone

from ..models import (
    Analysis, AnalyzedFile, AppSettings, Dependency, DependencyRelationship, Recommendation, RiskAnalysis,
)
from . import github_service
from .ai_analyzer import run_ai_assessment
from .code_extractor import extract_code_info
from .dependency_analyzer import analyze_dependencies
from .errors import AnalyzerError
from .impact_analyzer import analyze_impact
from .repository_scanner import scan_repository
from .requirement_analyzer import analyze_requirements
from .risk_analyzer import assess_risk, rule_based_recommendations
from .security import redact_secrets

logger = logging.getLogger("analyzer")
DEP_TYPES = {"python", "npm", "maven", "composer", "java", "php"}


def _stage(analysis, index, detail=""):
    analysis.current_stage = index
    analysis.stage_detail = detail[:255]
    analysis.status = Analysis.Status.RUNNING
    analysis.save(update_fields=["current_stage", "stage_detail", "status", "updated_at"])


def start_analysis(analysis):
    if settings.ANALYZER["RUN_IN_BACKGROUND"]:
        threading.Thread(target=_thread_entry, args=(analysis.pk,), daemon=True).start()
    else:
        run_analysis(analysis.pk)


def _thread_entry(pk):
    close_old_connections()
    try:
        run_analysis(pk)
    finally:
        close_old_connections()


def run_analysis(pk):
    analysis = Analysis.objects.get(pk=pk)
    try:
        _run(analysis)
    except AnalyzerError as exc:
        _fail(analysis, exc.code, exc.message)
    except Exception:  # never expose tracebacks to users
        logger.exception("Analysis %s failed unexpectedly", pk)
        _fail(analysis, "analysis_failure", "An unexpected error occurred while analysing the repository. Please try again.")
    return Analysis.objects.get(pk=pk)


def _fail(analysis, code, message):
    analysis.status = Analysis.Status.FAILED
    analysis.error_code = code
    analysis.error_message = message[:2000]
    analysis.completed_at = timezone.now()
    analysis.save()


def _run(analysis):
    stages = Analysis.STAGES
    _stage(analysis, 0, "Checking the URL format and repository accessibility")
    ref = github_service.parse_repository_url(analysis.repository_url)
    analysis.repository_owner, analysis.repository_name = ref.owner, ref.name
    analysis.save(update_fields=["repository_owner", "repository_name"])
    repo_meta = github_service.check_repository(ref)

    with github_service.working_directory() as workdir:
        _stage(analysis, 1, f"Downloading {ref.full_name}")
        repo_path, method = github_service.retrieve_repository(ref, workdir, repo_meta.get("default_branch", ""))

        _stage(analysis, 2, "Reading files (code is never executed)")
        scan = scan_repository(repo_path)
        summary = scan.summary()

        _stage(analysis, 3, f"Parsing {len(scan.readable_files)} files for imports and dependencies")
        code_infos = {}
        for sf in scan.readable_files:
            info = extract_code_info(sf)
            if info:
                code_infos[sf.path] = info
        graph = analyze_dependencies(scan, code_infos)

        _stage(analysis, 4, f"Resolved {len(graph.internal_edges)} internal relationships")
        req = analyze_requirements(
            analysis.old_requirement, analysis.new_requirement, [r.name for r in graph.dependencies.values()]
        )

        _stage(analysis, 5, "Scoring files with dependency, filename, keyword, import and API signals")
        impact = analyze_impact(scan, code_infos, graph, req)

        _stage(analysis, 6, "Applying rule-based risk factors")
        risk = assess_risk(impact, req, scan, graph)

        _stage(analysis, 7, "Creating rule-based recommendations and optional AI assessment")
        app_settings = AppSettings.load()
        ai = run_ai_assessment(
            {"enabled": app_settings.ollama_enabled, "url": app_settings.ollama_url, "model": app_settings.ollama_model,
             "timeout": settings.OLLAMA["TIMEOUT_SECONDS"]},
            req, scan, summary, impact, risk,
        )

        _stage(analysis, 8, "Saving results")
        parse_notes = [f"{p}: {i.parse_error}" for p, i in code_infos.items() if i.parse_error][:20]
        metadata = {
            "repository": {**repo_meta, "retrieval_method": method, "full_name": ref.full_name, "url": ref.canonical_url,
                           "is_demo": ref.demo},
            "scan": summary,
            "requirements": req.to_dict(),
            "graph": impact.graph,
            "dependency_summary": {
                "manifests": graph.manifests_parsed,
                "total": len(graph.dependencies),
                "internal_relationships": len(graph.internal_edges),
                "inferred_relationships": sum(1 for e in graph.internal_edges if e.detection_type == "inferred"),
            },
            "code_overview": {p: i.to_dict() for p, i in list(code_infos.items()) if p in {f.path for f in impact.files}},
            "parse_notes": parse_notes,
            "ai": {k: v for k, v in ai.items()},
            "risk_flags": risk.flags,
            "effort_hours": list(risk.effort_hours),
        }
        _save(analysis, scan, graph, impact, risk, ai, req, metadata)
    # working directory has been deleted here


@transaction.atomic
def _save(analysis, scan, graph, impact, risk, ai, req, metadata):
    analysis.files.all().delete()
    analysis.dependencies.all().delete()
    analysis.relationships.all().delete()
    analysis.recommendations.all().delete()
    RiskAnalysis.objects.filter(analysis=analysis).delete()

    AnalyzedFile.objects.bulk_create([
        AnalyzedFile(
            analysis=analysis, file_path=f.path[:500], file_type=f.language, relevance_score=f.score,
            match_type=f.match_type, reason=redact_secrets(f.reason())[:2000], evidence=f.evidence_list(),
            relationships=f.relationships,
        )
        for f in impact.files
    ])
    affected = {f.path for f in impact.files}
    target_keys = {r.key for r in impact.target_dependencies}
    deps = []
    for rec in graph.dependencies.values():
        if rec.key in target_keys:
            relevance = Dependency.Relevance.DIRECT
        elif rec.used_in & affected:
            relevance = Dependency.Relevance.INDIRECT
        else:
            relevance = Dependency.Relevance.NONE
        deps.append(Dependency(
            analysis=analysis, name=rec.name[:200], dependency_type=rec.ecosystem if rec.ecosystem in DEP_TYPES else "other",
            version=rec.version[:100], related_file=", ".join(rec.manifests)[:500], declared=rec.declared,
            imported=rec.imported, used_in_files=sorted(rec.used_in)[:50], relevance=relevance,
        ))
    Dependency.objects.bulk_create(deps[:2000], ignore_conflicts=True)

    rels, seen = [], set()
    for e in graph.internal_edges + [e for e in graph.package_edges if e.source in affected]:
        key = (e.source[:500], e.target[:500], e.relationship_type)
        if key in seen:
            continue
        seen.add(key)
        rels.append(DependencyRelationship(
            analysis=analysis, source=key[0], target=key[1], relationship_type=e.relationship_type,
            detection_type=e.detection_type, detail=e.detail[:300],
        ))
    DependencyRelationship.objects.bulk_create(rels[:5000], ignore_conflicts=True)

    RiskAnalysis.objects.create(
        analysis=analysis, risk_level=risk.risk_level, risk_score=risk.risk_score, impact_score=risk.impact_score,
        complexity=risk.complexity, estimated_effort=risk.estimated_effort, summary=risk.summary, factors=risk.factors,
        potential_failures=risk.potential_failures, testing_requirements=risk.testing_requirements,
        ai_assessment=ai if ai.get("used") else {},
    )
    recs = [
        Recommendation(analysis=analysis, recommendation=text, priority=prio, source_type="rule", order=i)
        for i, (text, prio) in enumerate(rule_based_recommendations(impact, risk, req))
    ]
    if ai.get("used"):
        recs += [
            Recommendation(analysis=analysis, recommendation=c["change"], priority=c["priority"], source_type="ai", order=i)
            for i, c in enumerate(ai.get("suggested_changes", []))
        ]
    Recommendation.objects.bulk_create(recs)

    analysis.analysis_metadata = metadata
    analysis.result_summary = risk.summary
    analysis.status = Analysis.Status.COMPLETED
    analysis.current_stage = len(Analysis.STAGES)
    analysis.stage_detail = "Analysis complete"
    analysis.completed_at = timezone.now()
    analysis.error_code = ""
    analysis.error_message = ""
    analysis.save()

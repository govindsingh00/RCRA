"""
Optional local AI assessment through Ollama (free, runs on the user's machine).

AI only *enhances* the rule-based result. When Ollama is not installed, not
running, or returns an unusable answer, the analysis continues without it.
Only a limited, redacted context is sent: never the whole repository and never
sensitive files.
"""
import json
import logging
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

from .requirement_analyzer import build_term_pattern, identifier_text
from .security import redact_secrets

logger = logging.getLogger("analyzer")
MAX_SNIPPET_CHARS = 3000
MAX_FILES_IN_PROMPT = 10


class AIUnavailable(Exception):
    pass


def _validate_url(base_url):
    parsed = urlparse(base_url or "")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise AIUnavailable("Ollama URL must be an http(s) URL such as http://localhost:11434.")
    return base_url.rstrip("/")


def _request(url, payload=None, timeout=10):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(4 * 1024 * 1024).decode("utf-8"))


def check_status(base_url, model, timeout=5):
    """Return a dict describing whether Ollama is reachable and the model is installed."""
    try:
        base = _validate_url(base_url)
        data = _request(f"{base}/api/tags", timeout=timeout)
    except AIUnavailable as exc:
        return {"available": False, "model_available": False, "models": [], "message": str(exc)}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"available": False, "model_available": False, "models": [],
                "message": f"Ollama is not reachable at {base_url}. Install/start Ollama or disable AI in Settings."}
    models = sorted(m.get("name", "") for m in data.get("models", []) if isinstance(m, dict))
    wanted = model if ":" in model else f"{model}:latest"
    model_ok = model in models or wanted in models
    msg = f"Connected. Model '{model}' is installed." if model_ok else (
        f"Connected, but model '{model}' is not installed. Run: ollama pull {model}")
    return {"available": True, "model_available": model_ok, "models": models[:30], "message": msg}


def collect_snippets(impact, scan, req, max_chars=MAX_SNIPPET_CHARS):
    files = scan.by_path()
    patterns = [build_term_pattern(t) for t in req.primary_terms[:6]]
    out, used = [], 0
    for fi in impact.files[:4]:
        sf = files.get(fi.path)
        if not sf or sf.content is None or sf.is_sensitive:
            continue
        lines = sf.content.splitlines()
        id_lines = identifier_text(sf.content).splitlines()
        keep = set()
        for i, line in enumerate(id_lines):
            if any(p.search(line) for p in patterns) or re.match(r"\s*(import|from|require|const .*require)\b", lines[i] if i < len(lines) else ""):
                keep.update(range(max(0, i - 1), min(len(lines), i + 2)))
        if not keep:
            keep = set(range(min(10, len(lines))))
        selected = [f"{n + 1}: {lines[n][:160]}" for n in sorted(keep)[:20]]
        snippet = redact_secrets("\n".join(selected))
        if used + len(snippet) > max_chars:
            break
        used += len(snippet)
        out.append({"file": fi.path, "snippet": snippet})
    return out


def build_prompt(req, scan_summary, impact, risk, snippets):
    context = {
        "old_requirement": req.old_text,
        "new_requirement": req.new_text,
        "change_type": req.change_type,
        "technologies": [{"name": t["name"], "role": t["role"], "category": t["category"]} for t in req.technologies],
        "languages": [l["language"] for l in scan_summary.get("languages", [])],
        "detected_affected_files": [
            {"file": f.path, "impact_score": f.score, "match_type": f.match_type, "reason": f.reason()[:240]}
            for f in impact.files[:MAX_FILES_IN_PROMPT]
        ],
        "detected_dependencies": [r.name for r in impact.target_dependencies][:20],
        "relationships": [
            f"{r['file']} ({r['direction']}, {r['detection']})" for f in impact.files[:5] for r in f.relationships[:4]
        ][:25],
        "rule_based_impact_score": impact.overall_score,
        "rule_based_risk": {"level": risk.risk_level, "score": risk.risk_score, "complexity": risk.complexity,
                            "effort": risk.estimated_effort, "flags": risk.flags},
        "code_snippets": snippets,
    }
    instructions = (
        "You are a senior software engineer reviewing a requirement change. Use ONLY the provided context. "
        "Do not invent files or dependencies. If you think another file or component may be affected, put it in "
        "'additional_components' (it will be labelled AI Suggested). Respond with a single JSON object with keys: "
        "risk_explanation (string), complexity_interpretation (string), potential_failures (list of strings), "
        "testing_recommendations (list of strings), suggested_changes (list of objects with 'change' and 'priority' "
        "high|medium|low), estimated_effort (string), overall_impact (string), additional_components (list of objects "
        "with 'name' and 'reason'). Keep each string under 300 characters."
    )
    return instructions + "\n\nCONTEXT:\n" + json.dumps(context, indent=1)


def _as_str_list(value, limit=8):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out = []
    for v in value:
        if isinstance(v, dict):
            v = v.get("change") or v.get("text") or v.get("description") or json.dumps(v)
        if v:
            out.append(str(v)[:400])
    return out[:limit]


def parse_ai_response(text, detected_files):
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        m = re.search(r"\{.*\}", text or "", re.S)
        if not m:
            raise AIUnavailable("The AI response was not valid JSON.")
        try:
            data = json.loads(m.group(0))
        except ValueError:
            raise AIUnavailable("The AI response was not valid JSON.")
    if not isinstance(data, dict):
        raise AIUnavailable("The AI response had an unexpected format.")
    changes = []
    for item in data.get("suggested_changes") or []:
        if isinstance(item, dict):
            text_ = str(item.get("change") or item.get("description") or "").strip()
            prio = str(item.get("priority", "medium")).lower()
        else:
            text_, prio = str(item).strip(), "medium"
        if text_:
            changes.append({"change": text_[:400], "priority": prio if prio in ("high", "medium", "low") else "medium"})
    detected = set(detected_files)
    detected_names = {p.rsplit("/", 1)[-1] for p in detected}
    extra = []
    for item in data.get("additional_components") or []:
        name = item.get("name") if isinstance(item, dict) else str(item)
        reason = item.get("reason", "") if isinstance(item, dict) else ""
        if name and name not in detected and name not in detected_names:
            extra.append({"name": str(name)[:200], "reason": str(reason)[:300], "label": "AI Suggested"})
    result = {
        "risk_explanation": str(data.get("risk_explanation", ""))[:1200],
        "complexity_interpretation": str(data.get("complexity_interpretation", ""))[:800],
        "potential_failures": _as_str_list(data.get("potential_failures")),
        "testing_recommendations": _as_str_list(data.get("testing_recommendations")),
        "suggested_changes": changes[:8],
        "estimated_effort": str(data.get("estimated_effort", ""))[:300],
        "overall_impact": str(data.get("overall_impact", ""))[:1200],
        "additional_components": extra[:8],
    }
    if not any([result["risk_explanation"], result["overall_impact"], result["suggested_changes"]]):
        raise AIUnavailable("The AI response did not contain an assessment.")
    return result


def run_ai_assessment(config, req, scan, scan_summary, impact, risk):
    """Return ``{"used": bool, "status": str, "model": str, ...assessment}``. Never raises."""
    if not config.get("enabled"):
        return {"used": False, "status": "disabled", "message": "AI assistance is disabled in Settings. Rule-based analysis was used."}
    status = check_status(config["url"], config["model"])
    if not status["available"]:
        return {"used": False, "status": "unavailable", "message": status["message"] + " Rule-based analysis was used."}
    if not status["model_available"]:
        return {"used": False, "status": "model_missing", "message": status["message"] + " Rule-based analysis was used."}
    snippets = collect_snippets(impact, scan, req)
    prompt = build_prompt(req, scan_summary, impact, risk, snippets)
    try:
        base = _validate_url(config["url"])
        data = _request(
            f"{base}/api/generate",
            {"model": config["model"], "prompt": prompt, "stream": False, "format": "json",
             "options": {"temperature": 0.2, "num_ctx": 4096, "num_predict": 900}},
            timeout=config.get("timeout", 300),
        )
        assessment = parse_ai_response(data.get("response", ""), [f.path for f in impact.files])
    except AIUnavailable as exc:
        return {"used": False, "status": "invalid_response", "message": f"{exc} Rule-based analysis was used."}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("Ollama request failed: %s: %s", exc.__class__.__name__, exc)
        return {"used": False, "status": "unavailable", "message": "The AI request failed or timed out. Rule-based analysis was used."}
    assessment.update({"used": True, "status": "used", "model": config["model"],
                       "message": f"AI-assisted assessment generated locally by Ollama ({config['model']}).",
                       "files_shared": [s["file"] for s in snippets]})
    return assessment

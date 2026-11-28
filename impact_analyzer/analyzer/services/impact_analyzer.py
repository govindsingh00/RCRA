"""
Impact scoring.

Every file can collect at most one piece of evidence per signal, so the same
evidence is never counted twice. Points per signal (transparent methodology):

====================================  =======================================
Signal                                Points
====================================  =======================================
Direct dependency match               +40  (imports/declares a target package)
Filename match                        +20  (primary term) / +10 (related term)
Code keyword match                    +15  (primary term) / +8  (related term)
Imports an affected module            +15  (one hop) / +8 (two hops)
API relationship                      +10  (primary term or inferred route) / +5 (related term)
====================================  =======================================

The maximum possible sum is 100, so the score is already on a 0-100 scale and
is capped at 100. These are heuristic estimates, not validated predictions.
"""
import re
from dataclasses import dataclass, field

from .dependency_analyzer import normalize_name
from .requirement_analyzer import build_term_pattern, identifier_text

WEIGHTS = {"dependency": 40, "filename": 20, "keyword": 15, "imports_affected": 15, "api": 10}
SECONDARY = {"filename": 10, "keyword": 8, "imports_affected": 8, "api": 5}
SIGNAL_LABELS = {
    "dependency": "Direct dependency match",
    "filename": "Filename match",
    "keyword": "Code keyword match",
    "imports_affected": "Imports an affected module",
    "api": "API relationship",
}
INCLUDE_THRESHOLD = 15
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "pipfile.lock", "composer.lock"}
BANDS = [(80, "Very High"), (60, "High"), (40, "Medium"), (20, "Low"), (0, "Minimal")]


def classify_score(score):
    for minimum, label in BANDS:
        if score >= minimum:
            return label
    return "Minimal"


@dataclass
class FileImpact:
    path: str
    language: str
    evidence: dict = field(default_factory=dict)  # signal -> {points, detail, strength}
    relationships: list = field(default_factory=list)
    is_test: bool = False
    is_frontend: bool = False
    is_dependency_file: bool = False

    @property
    def score(self):
        return min(100, sum(e["points"] for e in self.evidence.values()))

    @property
    def level(self):
        return classify_score(self.score)

    @property
    def is_direct(self):
        if "dependency" in self.evidence:
            return True
        return any(self.evidence.get(s, {}).get("strength") == "primary" for s in ("filename", "keyword"))

    @property
    def match_type(self):
        return "direct" if self.is_direct else "contextual"

    def add(self, signal, detail, strength="primary"):
        if signal in self.evidence:
            return False
        points = WEIGHTS[signal] if strength == "primary" else SECONDARY[signal]
        self.evidence[signal] = {"points": points, "detail": detail, "strength": strength}
        return True

    def evidence_list(self):
        order = list(WEIGHTS)
        return [
            {"signal": s, "label": SIGNAL_LABELS[s], "points": e["points"], "detail": e["detail"], "strength": e["strength"]}
            for s, e in sorted(self.evidence.items(), key=lambda kv: order.index(kv[0]))
        ]

    def reason(self):
        parts = [e["detail"] for e in self.evidence_list()]
        text = "; ".join(parts)
        return (text[:1].upper() + text[1:] + ".") if text else ""


@dataclass
class ImpactResult:
    files: list
    overall_score: int
    target_dependencies: list
    new_dependencies_present: list
    graph: dict
    scanned_candidates: int

    @property
    def level(self):
        return classify_score(self.overall_score)


def _path_tokens(path):
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", path)
    return " ".join(t for t in re.split(r"[/_\-.\s]+", spaced.lower()) if t)


def _match_dependency(record, aliases, packages):
    names = record.match_names
    if names & packages:
        return True
    if names & aliases:
        return True
    return any(len(a) >= 4 and a in record.tokens for a in aliases)


def _lines_with(pattern, id_text, limit=3):
    lines = []
    for m in pattern.finditer(id_text):
        line = id_text.count("\n", 0, m.start()) + 1
        if line not in lines:
            lines.append(line)
        if len(lines) >= limit:
            break
    return lines


def analyze_impact(scan, code_infos, graph, req):
    files_by_path = scan.by_path()
    primary = [(t, build_term_pattern(t)) for t in req.primary_terms]
    secondary = [(t, build_term_pattern(t)) for t in req.secondary_terms]
    aliases = {normalize_name(a) for t in req.target_technologies for a in t["aliases"]}
    if not req.target_technologies:
        aliases = {normalize_name(t) for t in req.primary_terms if len(t) >= 3}
    packages = {normalize_name(p) for p in req.target_packages}
    new_aliases = {normalize_name(a) for t in req.added for a in t["aliases"]}
    new_packages = {normalize_name(p) for p in req.new_packages}

    target_deps = {k: r for k, r in graph.dependencies.items() if _match_dependency(r, aliases, packages)}
    new_present = [r for r in graph.dependencies.values() if _match_dependency(r, new_aliases, new_packages) and r.key not in target_deps]

    impacts = {}

    def impact_for(path):
        if path not in impacts:
            sf = files_by_path[path]
            impacts[path] = FileImpact(
                path=path, language=sf.language, is_test=sf.is_test, is_frontend=sf.is_frontend,
                is_dependency_file=sf.is_dependency_file,
            )
        return impacts[path]

    # Signal 1: direct dependency (imports or declares a target package)
    for rec in target_deps.values():
        for manifest in rec.manifests:
            if manifest in files_by_path:
                impact_for(manifest).add("dependency", f"declares the '{rec.name}' dependency")
        for path in sorted(rec.used_in):
            if path in files_by_path:
                edges = [e for e in graph.package_edges if e.source == path and e.target == rec.name]
                where = f" ({edges[0].detail})" if edges else ""
                impact_for(path).add("dependency", f"directly imports the '{rec.name}' package{where}")

    # Signals 2-4: filename, code keyword, API endpoint text
    for sf in scan.files:
        if sf.is_sensitive:
            continue
        tokens = _path_tokens(sf.path)
        for strength, terms in (("primary", primary), ("secondary", secondary)):
            hit = next((t for t, pat in terms if pat.search(tokens)), None)
            if hit:
                impact_for(sf.path).add("filename", f"file path matches '{hit}'", strength)
                break
        if sf.content is None or sf.name.lower() in LOCKFILES:
            continue
        id_text = identifier_text(sf.content)
        for strength, terms in (("primary", primary), ("secondary", secondary)):
            found = []
            for t, pat in terms:
                if pat.search(id_text):
                    found.append((t, pat))
            if found:
                t, pat = found[0]
                count = len(pat.findall(id_text))
                lines = _lines_with(pat, id_text)
                names = ", ".join(f"'{x}'" for x, _ in found[:3])
                detail = f"code references {names} ({count} occurrence{'s' if count != 1 else ''} of '{t}', e.g. line {', '.join(map(str, lines))})"
                impact_for(sf.path).add("keyword", detail, strength)
                break
        info = code_infos.get(sf.path)
        if info and info.api_calls:
            for strength, terms in (("primary", primary), ("secondary", secondary)):
                call = next(
                    ((c, t) for c in info.api_calls for t, pat in terms if pat.search(identifier_text(c.url))), None
                )
                if call:
                    c, t = call
                    impact_for(sf.path).add(
                        "api", f"calls API endpoint '{c.url}' related to '{t}' (line {c.line})", strength
                    )
                    break

    # Signal 5: relationships with directly affected modules
    direct = {p for p, fi in impacts.items() if fi.is_direct and not fi.is_dependency_file}
    import_edges = [e for e in graph.internal_edges if e.relationship_type in ("imports", "includes")]
    api_edges = [e for e in graph.internal_edges if e.relationship_type == "calls-api"]
    level1 = set()
    for e in import_edges:
        if e.target in direct and e.source != e.target and e.source in files_by_path:
            if impact_for(e.source).add("imports_affected", f"imports affected module '{e.target}' ({e.detail})"):
                level1.add(e.source)
    for e in import_edges:
        if e.target in level1 and e.source not in direct and e.source not in level1:
            impact_for(e.source).add(
                "imports_affected", f"indirectly depends on affected code via '{e.target}'", "secondary"
            )
    affected_now = {p for p, fi in impacts.items() if fi.score >= INCLUDE_THRESHOLD}
    for e in api_edges:
        route_deps = {x.target for x in import_edges if x.source == e.target}
        if e.target in affected_now or route_deps & direct:
            impact_for(e.source).add("api", f"calls a backend endpoint served by '{e.target}' (inferred: {e.detail})")

    # Relationships for display
    for path, fi in impacts.items():
        rels = []
        for e in graph.internal_edges:
            if e.source == path:
                rels.append({"direction": "uses", "file": e.target, "type": e.relationship_type, "detection": e.detection_type})
            elif e.target == path:
                rels.append({"direction": "used by", "file": e.source, "type": e.relationship_type, "detection": e.detection_type})
        for rec in target_deps.values():
            if path in rec.used_in:
                rels.append({"direction": "uses", "file": rec.name, "type": "package", "detection": "detected"})
        fi.relationships = rels[:25]

    affected = sorted(
        (fi for fi in impacts.values() if fi.score >= INCLUDE_THRESHOLD), key=lambda f: (-f.score, f.path)
    )
    overall = overall_impact_score(affected)
    graph_data = build_graph(affected, graph, target_deps, new_present, req, files_by_path)
    return ImpactResult(
        files=affected, overall_score=overall, target_dependencies=list(target_deps.values()),
        new_dependencies_present=new_present, graph=graph_data, scanned_candidates=len(impacts),
    )


def overall_impact_score(affected):
    """70% from the average of the five highest file scores + up to 30 points for breadth (3 per file)."""
    if not affected:
        return 0
    top = [f.score for f in affected[:5]]
    return min(100, round(0.7 * (sum(top) / len(top)) + min(30, 3 * len(affected))))


def _node_group(fi):
    if fi.is_dependency_file:
        return "manifest"
    if fi.is_test:
        return "test"
    if fi.is_frontend:
        return "frontend"
    return "backend"


def build_graph(affected, graph, target_deps, new_present, req, files_by_path, max_related=40):
    """Nodes/edges for the vis-network dependency graph, built only from real relationships."""
    nodes, edges = {}, []
    affected_paths = {f.path for f in affected}

    def add_node(node_id, label, group, title="", score=None):
        if node_id not in nodes:
            nodes[node_id] = {"id": node_id, "label": label, "group": group, "title": title}
            if score is not None:
                nodes[node_id]["score"] = score

    for t in req.target_technologies:
        add_node(f"tech:{t['key']}", t["name"], "technology", f"Technology in requirement ({t['role']})")
    for rec in target_deps.values():
        add_node(f"pkg:{rec.name}", rec.name, "package", f"{rec.ecosystem} package (target technology)")
        for t in req.target_technologies:
            edges.append({"from": f"tech:{t['key']}", "to": f"pkg:{rec.name}", "type": "provided-by", "detection": "inferred",
                          "title": "Package matches the technology name/alias"})
            break
    for rec in new_present:
        add_node(f"pkg:{rec.name}", rec.name, "newpackage", f"{rec.ecosystem} package for the new technology (already present)")

    for fi in affected:
        add_node(f"file:{fi.path}", fi.path.rsplit("/", 1)[-1], _node_group(fi),
                 f"{fi.path}\nImpact score: {fi.score} ({fi.level})\n{fi.reason()[:300]}", fi.score)

    seen = set()
    for e in graph.package_edges:
        if e.source in affected_paths and f"pkg:{e.target}" in nodes:
            key = (e.source, e.target, e.relationship_type)
            if key not in seen:
                seen.add(key)
                edges.append({"from": f"file:{e.source}", "to": f"pkg:{e.target}", "type": e.relationship_type,
                              "detection": "detected", "title": e.detail})
    related = 0
    for e in graph.internal_edges:
        if e.source in affected_paths or e.target in affected_paths:
            for p in (e.source, e.target):
                if f"file:{p}" not in nodes:
                    if related >= max_related:
                        break
                    related += 1
                    sf = files_by_path.get(p)
                    add_node(f"file:{p}", p.rsplit("/", 1)[-1], "related", f"{p}\nConnected file (not scored as affected)")
            if f"file:{e.source}" in nodes and f"file:{e.target}" in nodes:
                edges.append({"from": f"file:{e.source}", "to": f"file:{e.target}", "type": e.relationship_type,
                              "detection": e.detection_type, "title": e.detail})
    # Contextual links: files that mention a target technology without importing a package.
    tech_ids = [n for n in nodes if n.startswith("tech:")]
    if tech_ids:
        for fi in affected:
            if "dependency" not in fi.evidence and fi.evidence.get("keyword", {}).get("strength") == "primary":
                edges.append({"from": f"file:{fi.path}", "to": tech_ids[0], "type": "mentions", "detection": "inferred",
                              "title": "Code mentions the technology (keyword match)"})
    return {"nodes": list(nodes.values()), "edges": edges}

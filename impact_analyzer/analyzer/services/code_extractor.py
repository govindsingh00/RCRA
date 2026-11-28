"""
Static code extraction. Python uses the ``ast`` module (parsing only, never
executing). Other languages use lightweight regular-expression patterns, so
their results are *pattern-based*, not full semantic analysis.
"""
import ast
import re
from dataclasses import dataclass, field

MAX_ITEMS = 300


@dataclass
class ImportRef:
    module: str
    line: int
    kind: str  # import | from-import | require | dynamic-import | export-from | use | include | script | stylesheet
    names: list = field(default_factory=list)
    level: int = 0  # Python relative import level


@dataclass
class ApiCall:
    url: str
    line: int
    method: str = ""
    client: str = ""  # fetch | axios | requests | http | literal


@dataclass
class CodeInfo:
    path: str
    language: str
    parser: str = "pattern"  # ast | pattern | ast-fallback
    imports: list = field(default_factory=list)
    classes: list = field(default_factory=list)
    functions: list = field(default_factory=list)
    calls: list = field(default_factory=list)
    api_calls: list = field(default_factory=list)
    routes: list = field(default_factory=list)  # endpoint paths this file defines
    parse_error: str = ""

    def to_dict(self):
        return {
            "parser": self.parser,
            "imports": [i.module for i in self.imports][:50],
            "classes": self.classes[:50],
            "functions": self.functions[:50],
            "api_calls": [c.url for c in self.api_calls][:30],
            "routes": self.routes[:30],
        }


def _line_of(text, index):
    return text.count("\n", 0, index) + 1


def _add_unique(items, value):
    if value and value not in items and len(items) < MAX_ITEMS:
        items.append(value)


# ---------------------------------------------------------------------------
# Python (AST)
# ---------------------------------------------------------------------------
ROUTE_FUNCS = {"path", "re_path", "url", "route", "get", "post", "put", "delete", "patch", "api_route", "add_url_rule"}
HTTP_CLIENT_ROOTS = {"requests", "httpx", "aiohttp", "urllib"}


def _dotted_name(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    elif isinstance(node, ast.Call):
        inner = _dotted_name(node.func)
        if inner:
            parts.append(inner + "()")
    return ".".join(reversed(parts))


def _looks_like_endpoint(value):
    return bool(re.match(r"^/?(api|v\d+|graphql|webhooks?)(/|$)", value)) or bool(re.match(r"^https?://", value))


def extract_python(path, content):
    info = CodeInfo(path=path, language="Python", parser="ast")
    try:
        tree = ast.parse(content, filename=path)
    except (SyntaxError, ValueError) as exc:
        info.parser = "ast-fallback"
        info.parse_error = f"Python syntax could not be parsed ({exc.__class__.__name__}); used pattern matching."
        _python_regex_fallback(info, content)
        return info

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                info.imports.append(ImportRef(module=alias.name, line=node.lineno, kind="import"))
        elif isinstance(node, ast.ImportFrom):
            info.imports.append(
                ImportRef(
                    module=node.module or "",
                    line=node.lineno,
                    kind="from-import",
                    names=[a.name for a in node.names],
                    level=node.level or 0,
                )
            )
        elif isinstance(node, ast.ClassDef):
            _add_unique(info.classes, node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _add_unique(info.functions, node.name)
        elif isinstance(node, ast.Call):
            name = _dotted_name(node.func)
            _add_unique(info.calls, name)
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                leaf = name.rsplit(".", 1)[-1]
                root = name.split(".", 1)[0]
                if root in HTTP_CLIENT_ROOTS:
                    info.api_calls.append(ApiCall(url=first.value, line=node.lineno, method=leaf, client=root))
                elif leaf in ROUTE_FUNCS and len(first.value) < 200 and "\n" not in first.value:
                    if leaf in ("path", "re_path", "url") or first.value.startswith("/"):
                        _add_unique(info.routes, first.value)
    return info


def _python_regex_fallback(info, content):
    for m in re.finditer(r"^\s*import\s+([\w.]+)", content, re.M):
        info.imports.append(ImportRef(module=m.group(1), line=_line_of(content, m.start()), kind="import"))
    for m in re.finditer(r"^\s*from\s+(\.*)([\w.]*)\s+import\s+([\w, ()*]+)", content, re.M):
        names = [n.strip(" ()") for n in m.group(3).split(",") if n.strip(" ()")]
        info.imports.append(
            ImportRef(module=m.group(2), line=_line_of(content, m.start()), kind="from-import",
                      names=names, level=len(m.group(1)))
        )
    for m in re.finditer(r"^\s*class\s+(\w+)", content, re.M):
        _add_unique(info.classes, m.group(1))
    for m in re.finditer(r"^\s*(?:async\s+)?def\s+(\w+)", content, re.M):
        _add_unique(info.functions, m.group(1))


# ---------------------------------------------------------------------------
# JavaScript / TypeScript / Vue (patterns)
# ---------------------------------------------------------------------------
JS_IMPORT_PATTERNS = [
    (re.compile(r"""^\s*import\s+(?:type\s+)?(?:[\w*{}\s,$]+?\s+from\s+)?['"]([^'"\n]+)['"]""", re.M), "import"),
    (re.compile(r"""^\s*export\s+[^;\n]*?\s+from\s+['"]([^'"\n]+)['"]""", re.M), "export-from"),
    (re.compile(r"""\brequire\(\s*['"]([^'"\n]+)['"]\s*\)"""), "require"),
    (re.compile(r"""\bimport\(\s*['"]([^'"\n]+)['"]\s*\)"""), "dynamic-import"),
]
JS_FETCH = re.compile(r"""\bfetch\(\s*[`'"]([^`'"\n]+)[`'"](?:\s*,\s*\{[^}]*?method\s*:\s*['"](\w+)['"])?""")
JS_AXIOS = re.compile(r"""\b(?:axios|api|http|client|\$http)\.(get|post|put|delete|patch|request)\(\s*[`'"]([^`'"\n]+)[`'"]""")
JS_AXIOS_BARE = re.compile(r"""\baxios\(\s*[`'"]([^`'"\n]+)[`'"]""")
JS_ENDPOINT_LITERAL = re.compile(r"""[`'"]((?:https?://[^`'"\s]+)?/(?:api|v\d+|graphql|webhooks?)(?:/[^`'"\s]*)?)[`'"]""")
JS_ROUTE = re.compile(r"""\b(?:app|router|server|route)\.(get|post|put|delete|patch|all|use)\(\s*[`'"](/[^`'"\n]*)[`'"]""")
JS_CLASS = re.compile(r"\bclass\s+([A-Z_$][\w$]*)")
JS_FUNCTION = re.compile(r"\bfunction\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(")
JS_ARROW = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::\s*[^=;]+?)?=\s*(?:async\s*)?(?:<[^>]*>\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::\s*[^=;{]+?)?=>")


def _strip_js_comments(content):
    # Replace comments with spaces of equal length so line numbers stay correct.
    def blank(m):
        return re.sub(r"[^\n]", " ", m.group(0))

    return re.sub(r"/\*.*?\*/|(?<![:'\"`\\])//[^\n]*", blank, content, flags=re.S)


def extract_javascript(path, content, language="JavaScript"):
    info = CodeInfo(path=path, language=language, parser="pattern")
    code = _strip_js_comments(content)
    for pattern, kind in JS_IMPORT_PATTERNS:
        for m in pattern.finditer(code):
            info.imports.append(ImportRef(module=m.group(1), line=_line_of(code, m.start()), kind=kind))
    seen_urls = set()
    for m in JS_FETCH.finditer(code):
        info.api_calls.append(ApiCall(url=m.group(1), line=_line_of(code, m.start()), method=(m.group(2) or "GET").upper(), client="fetch"))
        seen_urls.add((m.group(1), _line_of(code, m.start())))
    for m in JS_AXIOS.finditer(code):
        line = _line_of(code, m.start())
        info.api_calls.append(ApiCall(url=m.group(2), line=line, method=m.group(1).upper(), client="axios"))
        seen_urls.add((m.group(2), line))
    for m in JS_AXIOS_BARE.finditer(code):
        line = _line_of(code, m.start())
        info.api_calls.append(ApiCall(url=m.group(1), line=line, client="axios"))
        seen_urls.add((m.group(1), line))
    for m in JS_ENDPOINT_LITERAL.finditer(code):
        line = _line_of(code, m.start())
        if (m.group(1), line) not in seen_urls:
            info.api_calls.append(ApiCall(url=m.group(1), line=line, client="literal"))
    for m in JS_ROUTE.finditer(code):
        _add_unique(info.routes, m.group(2))
    for m in JS_CLASS.finditer(code):
        _add_unique(info.classes, m.group(1))
    for m in JS_FUNCTION.finditer(code):
        _add_unique(info.functions, m.group(1))
    for m in JS_ARROW.finditer(code):
        _add_unique(info.functions, m.group(1))
    return info


# ---------------------------------------------------------------------------
# Java, PHP, HTML, CSS (patterns)
# ---------------------------------------------------------------------------
def extract_java(path, content):
    info = CodeInfo(path=path, language="Java")
    for m in re.finditer(r"^\s*import\s+(?:static\s+)?([\w.]+?)(\.\*)?\s*;", content, re.M):
        info.imports.append(ImportRef(module=m.group(1), line=_line_of(content, m.start()), kind="import"))
    for m in re.finditer(r"\b(?:class|interface|enum|record)\s+([A-Z]\w*)", content):
        _add_unique(info.classes, m.group(1))
    for m in re.finditer(r"(?:public|private|protected|static|\s)+[\w<>\[\],\s]+\s+(\w+)\s*\([^)]*\)\s*(?:throws[\w\s,]+)?\{", content):
        if m.group(1) not in ("if", "for", "while", "switch", "catch"):
            _add_unique(info.functions, m.group(1))
    for m in re.finditer(r'@(?:Get|Post|Put|Delete|Patch|Request)Mapping\(\s*(?:value\s*=\s*|path\s*=\s*)?"([^"]+)"', content):
        _add_unique(info.routes, m.group(1))
    for m in JS_ENDPOINT_LITERAL.finditer(content):
        info.api_calls.append(ApiCall(url=m.group(1), line=_line_of(content, m.start()), client="literal"))
    return info


def extract_php(path, content):
    info = CodeInfo(path=path, language="PHP")
    for m in re.finditer(r"^\s*use\s+([\w\\]+)", content, re.M):
        info.imports.append(ImportRef(module=m.group(1).strip("\\"), line=_line_of(content, m.start()), kind="use"))
    for m in re.finditer(r"""\b(?:require|include)(?:_once)?\s*\(?\s*(?:__DIR__\s*\.\s*)?['"]([^'"]+)['"]""", content):
        info.imports.append(ImportRef(module=m.group(1), line=_line_of(content, m.start()), kind="include"))
    for m in re.finditer(r"\b(?:class|interface|trait)\s+([A-Z]\w*)", content):
        _add_unique(info.classes, m.group(1))
    for m in re.finditer(r"\bfunction\s+(\w+)\s*\(", content):
        _add_unique(info.functions, m.group(1))
    for m in re.finditer(r"""Route::(?:get|post|put|delete|patch|any|match|resource)\(\s*['"]([^'"]+)['"]""", content):
        _add_unique(info.routes, m.group(1))
    for m in JS_ENDPOINT_LITERAL.finditer(content):
        info.api_calls.append(ApiCall(url=m.group(1), line=_line_of(content, m.start()), client="literal"))
    return info


def extract_html(path, content):
    info = CodeInfo(path=path, language="HTML")
    for m in re.finditer(r"""<script[^>]+src=["']([^"']+)["']""", content, re.I):
        info.imports.append(ImportRef(module=m.group(1), line=_line_of(content, m.start()), kind="script"))
    for m in re.finditer(r"""<link[^>]+href=["']([^"']+\.css[^"']*)["']""", content, re.I):
        info.imports.append(ImportRef(module=m.group(1), line=_line_of(content, m.start()), kind="stylesheet"))
    for m in re.finditer(r"""<form[^>]+action=["'](/[^"'{}]*)["']""", content, re.I):
        info.api_calls.append(ApiCall(url=m.group(1), line=_line_of(content, m.start()), method="POST", client="form"))
    inline = extract_javascript(path, content, "HTML")
    info.api_calls.extend(inline.api_calls)
    info.functions.extend(inline.functions[:50])
    return info


def extract_css(path, content, language="CSS"):
    info = CodeInfo(path=path, language=language)
    for m in re.finditer(r"""@(?:import|use|forward)\s+(?:url\()?\s*['"]?([^'")\s;]+)""", content):
        info.imports.append(ImportRef(module=m.group(1), line=_line_of(content, m.start()), kind="stylesheet"))
    return info


def extract_code_info(scanned_file):
    """Return :class:`CodeInfo` for a scanned file, or ``None`` for unsupported/unread files."""
    content = scanned_file.content
    if content is None:
        return None
    lang = scanned_file.language
    path = scanned_file.path
    if lang == "Python":
        return extract_python(path, content)
    if lang in ("JavaScript", "TypeScript", "Vue"):
        return extract_javascript(path, content, lang)
    if lang == "Java":
        return extract_java(path, content)
    if lang == "PHP":
        return extract_php(path, content)
    if lang == "HTML":
        return extract_html(path, content)
    if lang in ("CSS", "SCSS"):
        return extract_css(path, content, lang)
    return None

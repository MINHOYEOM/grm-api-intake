"""Check test code for mkdtemp allocations without a cleanup in scope."""

import ast
from pathlib import Path
import tokenize
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEST_DIRS = (ROOT / "tests", ROOT / "web" / "tests")
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (ast.Module, ast.ClassDef, ast.Lambda, *FUNCTIONS)
CLEANUP_CALLS = {"addCleanup", "addClassCleanup", "rmtree", "TemporaryDirectory"}
TEARDOWNS = {"setUp": "tearDown", "setUpClass": "tearDownClass"}

# Keys are (repository-relative POSIX path, qualified scope name).
ALLOWED_UNCLEANED: dict[tuple[str, str], str] = {}


def _calls_in(scope):
    """Visit calls in this body, stopping at nested scopes."""
    pending = [scope.body] if isinstance(scope, ast.Lambda) else list(scope.body)
    while pending:
        node = pending.pop()
        if isinstance(node, SCOPES):
            # Defaults, decorators and class bases are evaluated outside the body.
            for field, value in ast.iter_fields(node):
                if field == "body":
                    continue
                if isinstance(value, ast.AST):
                    pending.append(value)
                elif isinstance(value, list):
                    pending.extend(item for item in value if isinstance(item, ast.AST))
            continue
        if isinstance(node, ast.Call):
            yield node
        pending.extend(ast.iter_child_nodes(node))


def _call_name(call, aliases):
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    if isinstance(call.func, ast.Name):
        return aliases.get(call.func.id, call.func.id)
    return None


def _qualified_name(scope, parents):
    parts = []
    while scope is not None:
        if isinstance(scope, (ast.ClassDef, *FUNCTIONS)):
            parts.append(scope.name)
        elif isinstance(scope, ast.Lambda):
            parts.append("<lambda>")
        scope = parents.get(scope)
    return ".".join(reversed(parts)) or "<module>"


def _uncleaned_allocations(tree):
    nodes = list(ast.walk(tree))
    parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    aliases = {
        imported.asname: imported.name
        for node in nodes
        if isinstance(node, ast.ImportFrom) and node.module in {"tempfile", "shutil"}
        for imported in node.names
        if imported.asname
    }
    for scope in nodes:
        if not isinstance(scope, SCOPES):
            continue
        calls = list(_calls_in(scope))
        # dir= 로 이미 정리되는 부모 폴더 밑에 만드는 것은 따로 정리하지 않아도 새지 않는다.
        allocations = [call for call in calls if _call_name(call, aliases) == "mkdtemp"
                       and not any(k.arg == "dir" for k in call.keywords)]
        if not allocations or any(_call_name(call, aliases) in CLEANUP_CALLS for call in calls):
            continue
        owner = parents.get(scope)
        if isinstance(scope, FUNCTIONS) and isinstance(owner, ast.ClassDef):
            teardown = TEARDOWNS.get(scope.name)
            if any(
                isinstance(method, FUNCTIONS) and method.name == teardown
                and any(_call_name(call, aliases) in {"rmtree", "cleanup"}
                        for call in _calls_in(method))
                for method in owner.body
            ):
                continue
        for call in allocations:
            yield call.lineno, _qualified_name(scope, parents)


class NoLeakedTempdirsTest(unittest.TestCase):
    def test_mkdtemp_has_cleanup(self):
        for key, reason in ALLOWED_UNCLEANED.items():
            self.assertTrue(reason.strip(), f"Missing allowlist reason for {key}")

        violations = []
        for directory in TEST_DIRS:
            for path in sorted(directory.rglob("*.py")):
                relative_path = path.relative_to(ROOT).as_posix()
                with tokenize.open(path) as source:
                    tree = ast.parse(source.read(), filename=relative_path)
                for line, scope in _uncleaned_allocations(tree):
                    if (relative_path, scope) not in ALLOWED_UNCLEANED:
                        violations.append(f"{relative_path}:{line}: {scope}")

        self.assertFalse(violations, "mkdtemp without cleanup:\n" + "\n".join(violations))

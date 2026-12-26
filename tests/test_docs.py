"""The code in README.md and docs/ must work as it is written."""

import ast
import pathlib
import re
import textwrap

import pytest

REPO_ROOT = pathlib.Path(__file__).parents[1]
PAGES = [REPO_ROOT / "README.md", *sorted((REPO_ROOT / "docs").glob("*.md"))]
INJECTED = {"result", "response"}


def python_blocks(page: pathlib.Path) -> list[str]:
    blocks = re.findall(r"^( *)```python\n(.*?)^\1```", page.read_text(encoding="utf-8"), re.DOTALL | re.MULTILINE)
    return [textwrap.dedent(code) for _, code in blocks]


def is_client_call(decorator: ast.expr) -> bool:
    return (
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in {"get", "post", "put", "patch", "delete", "query", "mutation"}
    )


@pytest.mark.parametrize("page", [page for page in PAGES if page.name != "CHANGELOG.md"], ids=lambda page: page.name)
def test_injected_parameters_are_first(page):
    """Type checkers see the wrong signature if they aren't. See docs/injected-parameters.md."""
    wrong = []
    for code in python_blocks(page):
        if "❌" in code:
            continue
        try:
            tree = ast.parse(code)
        except SyntaxError:
            # Some blocks show only part of a file, e.g. `await` outside a function
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                map(is_client_call, node.decorator_list)
            ):
                names = [argument.arg for argument in node.args.args]
                injected = [argument.arg for argument in node.args.kwonlyargs if argument.arg in INJECTED]
                injected += [name for name in names if name in INJECTED]
                if names[: len(injected)] != injected:
                    wrong.append(node.name)
    assert wrong == []

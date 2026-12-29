"""
Run the Python examples of the documentation as a reader does, and check that each one shows something.

    check_docs.py [--server URL] [--fix] [PAGE...]

The blocks of a page run in order, in one namespace and one new process, with top-level `await`. This is the rule of
the Run buttons on the docs site too. It needs only the standard library and an installed clientele.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import builtins
import concurrent.futures
import dataclasses
import doctest
import inspect
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap
import traceback
import types
import typing
import warnings

REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
LIVE_SERVER = "https://api.clientele.dev"
# The server pages show servers that the reader writes, and clients generated from them. `make test-e2e` covers these.
NOT_CHECKED = {"CHANGELOG.md", "server-django-ninja.md", "server-drf.md", "server-fastapi.md"}
FENCE = re.compile(
    r"^(?P<indent> *)```(?P<language>python|pycon)(?P<marker>[^\n]*)\n(?P<code>.*?)^(?P=indent)```", re.S | re.M
)
VERBS = {"get", "post", "put", "patch", "delete", "query", "mutation", "websocket"}
BLOCK_SECONDS = 30
PAGE_SECONDS = 120


@dataclasses.dataclass
class Block:
    line: int
    language: str
    marker: str
    code: str
    indent: str
    span: tuple[int, int]

    @property
    def runs(self) -> bool:
        return ".no-run" not in self.marker

    @property
    def file_name(self) -> str | None:
        """A block that starts with `# books.py` is that file. Later blocks can import it."""
        match = re.match(r"# (\w+\.py)\n", self.code)
        return match and match[1]


def read_blocks(text: str) -> list[Block]:
    return [
        Block(
            line=text.count("\n", 0, match.start()) + 1,
            language=match["language"],
            marker=match["marker"],
            code=textwrap.dedent(match["code"]),
            indent=match["indent"],
            span=match.span("code"),
        )
        for match in FENCE.finditer(text)
    ]


# --- One page, in its own process ---------------------------------------------


def compile_example(code: str, flags: int = 0) -> typing.Any:
    # Without dont_inherit, the examples get the `from __future__ import annotations` of this file
    return compile(code, "<example>", "exec", flags | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT, dont_inherit=True)


def parse(code: str) -> ast.Module:
    return compile_example(code, ast.PyCF_ONLY_AST)


def execute(code: str, names: dict[str, typing.Any], runner: asyncio.Runner) -> None:
    compiled = compile_example(code)
    if not compiled.co_flags & inspect.CO_COROUTINE:
        exec(compiled, names)
        return

    async def run() -> None:
        async with asyncio.timeout(BLOCK_SECONDS):
            await types.FunctionType(compiled, names)()

    runner.run(run())


class Printed:
    """Replaces `print`, to know which statement of the block printed what."""

    def __init__(self) -> None:
        self.by_line: dict[int, str] = {}

    def __call__(self, *values: object, sep: str = " ", end: str = "\n", **_: object) -> None:
        frame, line = sys._getframe(1), 0
        while frame:
            if frame.f_code.co_filename == "<example>" and frame.f_code.co_name == "<module>":
                line = frame.f_lineno
            frame = frame.f_back
        self.by_line[line] = self.by_line.get(line, "") + sep.join(map(str, values)) + end


def with_outputs(code: str, printed: Printed) -> str:
    """The code, with what each statement printed below it as `#>` lines."""
    lines = code.splitlines()
    outputs: dict[int, str] = {}
    for statement in parse(code).body:
        text = "".join(t for n, t in printed.by_line.items() if statement.lineno <= n <= (statement.end_lineno or n))
        if text:
            outputs[statement.end_lineno or statement.lineno] = text
    result = []
    for number, line in enumerate(lines, 1):
        if not line.startswith("#>"):
            result.append(line)
        result += [f"#> {output}".rstrip() for output in outputs.get(number, "").splitlines()]
    return "\n".join(result) + "\n"


def never_called(blocks: list[Block]) -> list[tuple[Block, str]]:
    """Decorated functions that no later code uses. Such an example runs, but sends nothing."""
    found = []
    trees = [(block, parse(block.code)) for block in blocks if block.runs and block.language == "python"]
    pycon = " ".join(block.code for block in blocks if block.language == "pycon")
    for position, (block, tree) in enumerate(trees):
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            calls = [d.func for d in node.decorator_list if isinstance(d, ast.Call)]
            if not any(isinstance(call, ast.Attribute) and call.attr in VERBS for call in calls):
                continue
            used = any(
                isinstance(other, ast.Name | ast.alias)
                and (other.id if isinstance(other, ast.Name) else other.name) == node.name
                and (index > position or other.lineno > node.lineno)
                for index, (_, later) in enumerate(trees[position:], position)
                for other in ast.walk(later)
            )
            if not used and f"{node.name}(" not in pycon:
                found.append((block, node.name))
    return found


def check_page(page: pathlib.Path, server: str, fix: bool) -> int:
    warnings.simplefilter("ignore")
    text = page.read_text(encoding="utf-8")
    blocks = read_blocks(text)
    names: dict[str, typing.Any] = {"__name__": "__main__", "__builtins__": builtins}
    problems: list[str] = []
    fixed: dict[tuple[int, int], str] = {}
    ran = 0
    sys.path.insert(0, os.getcwd())
    compare = doctest.OutputChecker().check_output
    real_print = builtins.print

    with asyncio.Runner() as runner:
        for block in blocks:
            if not block.runs:
                continue
            ran += 1
            code = block.code.replace(LIVE_SERVER, server)
            printed = Printed()
            setattr(builtins, "print", printed)
            try:
                if block.language == "pycon":
                    for example in doctest.DocTestParser().get_examples(code):
                        value = eval(example.source, names)
                        if not compare(example.want, f"{value!r}\n", doctest.ELLIPSIS):
                            problems.append(f"{block.line}: the page shows {example.want!r}, the value is {value!r}")
                    continue
                if block.file_name:
                    pathlib.Path(block.file_name).write_text(code, encoding="utf-8")
                execute(code, names, runner)
            except BaseException as error:
                frames = [f for f in traceback.extract_tb(error.__traceback__) if f.filename == "<example>"]
                line = block.line + (frames[0].lineno or 0) if frames else block.line
                problems.append(f"{line}: {type(error).__name__}: {str(error)[:300]}")
                continue
            finally:
                setattr(builtins, "print", real_print)
            # The page has the address of the live server
            shown = Printed()
            shown.by_line = {n: t.replace(server, LIVE_SERVER) for n, t in printed.by_line.items()}
            output = "".join(shown.by_line.values())
            wanted = "".join(f"{line[2:].removeprefix(' ')}\n" for line in block.code.splitlines() if line[:2] == "#>")
            if output and not output.endswith("\n"):
                output += "\n"
            if not compare(
                wanted, "\n".join(line.rstrip() for line in output.splitlines()) + "\n" * bool(output), doctest.ELLIPSIS
            ):
                if fix:
                    fixed[block.span] = textwrap.indent(with_outputs(block.code, shown), block.indent)
                else:
                    problems.append(f"{block.line}: the page shows {wanted!r}, the example printed {output!r}")

    problems += [f"{block.line}: {name}() is never called" for block, name in never_called(blocks)]
    if fixed:
        for (start, end), code in sorted(fixed.items(), reverse=True):
            text = text[:start] + code + text[end:]
        page.write_text(text, encoding="utf-8")
    note = f", {len(fixed)} changed" if fixed else ""
    print(f"{page.name}: {ran} blocks run, {len(blocks) - ran} marked .no-run{note}")
    for problem in problems:
        print(f"  {page.name}:{problem}")
    sys.stdout.flush()
    return 1 if problems else 0


# --- All pages ----------------------------------------------------------------


def run_page(page: pathlib.Path, arguments: list[str]) -> tuple[int, str]:
    """An example can change the process (logging, the cache, imports), so each page has its own."""
    command = [sys.executable, "-I", __file__, "--one-page", *arguments, str(page)]
    with tempfile.TemporaryDirectory() as directory:
        try:
            done = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=PAGE_SECONDS)
        except subprocess.TimeoutExpired:
            return 1, f"{page.name}: not finished after {PAGE_SECONDS} seconds\n"
    # The log messages of the examples are on stderr. They matter only if the process broke.
    return done.returncode, done.stdout or done.stderr


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pages", nargs="*", type=pathlib.Path, help="default: README.md and docs/*.md")
    parser.add_argument("--server", default=LIVE_SERVER, help=f"call this server in place of {LIVE_SERVER}")
    parser.add_argument("--fix", action="store_true", help="write what the examples print into the pages")
    parser.add_argument("--one-page", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    server = options.server.rstrip("/")
    if options.one_page:
        return check_page(options.pages[0], server, options.fix)

    import clientele

    print(f"clientele from {pathlib.Path(clientele.__file__).parent}, server {server}")
    pages = [page.resolve() for page in options.pages] or [
        REPO_ROOT / "README.md",
        *(page for page in sorted((REPO_ROOT / "docs").glob("*.md")) if page.name not in NOT_CHECKED),
    ]
    arguments = ["--server", server, *(["--fix"] if options.fix else [])]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda page: run_page(page, arguments), pages))
    for _, output in results:
        print(output, end="")
    failed = sum(code != 0 for code, _ in results)
    print(f"{failed} of {len(pages)} pages have a problem" if failed else f"All {len(pages)} pages work")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""
Press each Run button of the built docs site in a real browser, and check that the example shows what the page says.

    check_run_buttons.py [--browser chromium|firefox|webkit] [--site site]

Build the site first. It needs playwright and its browser, and network access.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import pathlib
import sys
import threading
import typing

from playwright import sync_api  # ty: ignore[unresolved-import]

FIRST_RUN_MS = 90_000
RUN_MS = 30_000

# The state of button `i`: its status, the example and what it printed
READ = """i => {
    const bar = document.querySelectorAll('.run-bar')[i], output = bar.nextElementSibling;
    return [bar.querySelector('span').textContent, bar.previousElementSibling.querySelector('code').textContent,
            output.textContent];
}"""
FINISHED = "i => /Done|Failed/.test(document.querySelectorAll('.run-bar')[i].querySelector('span').textContent)"
# Not a real click, because the home page hides a button
PRESS = "i => document.querySelectorAll('.run-bar')[i].querySelector('button').click()"


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: typing.Any) -> None:
        pass


def missing_lines(example: str, output: str) -> list[str]:
    """The `#>` lines that were not printed. Log messages can be between them, and `...` matches anything."""
    printed = [line.rstrip() for line in output.splitlines()]
    shown = [line[3:].rstrip() for line in example.splitlines() if line.startswith("#>")]
    return [line for line in shown if "..." not in line and line not in printed]


def check_page(page: sync_api.Page, url: str) -> tuple[int, list[str]]:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector(".run-bar", state="attached")
    count = page.locator(".run-bar").count()
    problems = []
    for number in range(count):
        page.evaluate(PRESS, number)
        try:
            page.wait_for_function(FINISHED, arg=number, timeout=RUN_MS if number else FIRST_RUN_MS)
        except sync_api.TimeoutError:
            problems.append(f"example {number + 1}: not finished. Status: {page.evaluate(READ, number)[0]!r}")
            break
        status, example, output = page.evaluate(READ, number)
        if status == "Failed":
            problems.append(f"example {number + 1}: {output.strip()[-600:]}")
        elif missing := missing_lines(example, output):
            problems.append(f"example {number + 1}: the page shows {missing}, the example printed {output!r}")
    return count, problems


def check_site(context: sync_api.BrowserContext, site: pathlib.Path) -> int:
    handler = functools.partial(QuietHandler, directory=str(site))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    pages = [path for path in sorted(site.rglob("*.html")) if "data-run-examples" in path.read_text(encoding="utf-8")]
    failed = 0
    for path in pages:
        name = path.parent.relative_to(site).as_posix()
        page = context.new_page()
        count, problems = check_page(page, f"http://127.0.0.1:{server.server_port}/{name}/")
        page.close()
        print(f"{name}: {count} examples, {len(problems)} with a problem", flush=True)
        for problem in problems:
            print(f"  {problem}", flush=True)
        failed += bool(problems)
    server.shutdown()
    print(f"{failed} of {len(pages)} pages have a problem" if failed else f"All {len(pages)} pages work")
    return 1 if failed or not pages else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--browser", choices=["chromium", "firefox", "webkit"], default="chromium")
    parser.add_argument("--site", type=pathlib.Path, default=pathlib.Path("site"))
    options = parser.parse_args()
    with sync_api.sync_playwright() as playwright:
        browser = getattr(playwright, options.browser).launch()
        print(f"{options.browser} {browser.version}")
        return check_site(browser.new_context(), options.site)


if __name__ == "__main__":
    sys.exit(main())

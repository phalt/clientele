#!/usr/bin/env python3
"""
A disposable project that uses clientele the way a user does: from an installed wheel, not from this repository.

    uv run .claude/skills/verify-clientele/scripts/sandbox.py up
    uv run .claude/skills/verify-clientele/scripts/sandbox.py doctor RUN
    uv run .claude/skills/verify-clientele/scripts/sandbox.py exec RUN NAME -- COMMAND...
    uv run .claude/skills/verify-clientele/scripts/sandbox.py down RUN

RUN is the directory that `up` prints. Runs don't share anything, so several can exist at once.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import typing
import urllib.request

REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
JOURNEYS = pathlib.Path(__file__).resolve().parents[1] / "journeys"
CACHES = shutil.ignore_patterns("__pycache__", ".mypy_cache", ".ruff_cache")
PREFIX = "clientele-verify-"
STARTUP_SECONDS = 20


class Run:
    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        self.project = root / "project"
        self.evidence = root / "evidence"
        self.venv = root / "venv"
        self.wheels = root / "wheels"
        self.state_file = root / "state.json"

    @classmethod
    def open(cls, path: str) -> Run:
        run = cls(pathlib.Path(path).resolve())
        if not run.root.name.startswith(PREFIX) or not run.state_file.exists():
            sys.exit(f"{path} is not a live run. Start one with `up`.")
        return run

    @property
    def state(self) -> dict[str, typing.Any]:
        return json.loads(self.state_file.read_text())

    @property
    def environment(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
        env["VIRTUAL_ENV"] = str(self.venv)
        env["PATH"] = f"{self.venv / 'bin'}{os.pathsep}{env['PATH']}"
        env["TARGET_URL"] = self.state["url"]
        # Plain output, wide enough that rich doesn't wrap paths
        env.update(NO_COLOR="1", COLUMNS="200")
        return env


def _uv(*args: str) -> None:
    completed = subprocess.run(["uv", *args], cwd=REPO_ROOT, capture_output=True, text=True)
    if completed.returncode:
        raise RuntimeError(f"uv {shlex.join(args)}\n{completed.stderr}")


def _identity(url: str) -> dict[str, typing.Any] | None:
    # No proxy: the server is on this computer
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{url}/_sandbox", timeout=2) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def _start_server(run: Run) -> None:
    output = run.evidence / "server.log"
    command = [sys.executable, str(pathlib.Path(__file__).with_name("target.py")), run.root.name]
    with output.open("w") as log:
        process = subprocess.Popen(
            [*command, str(run.evidence / "requests.jsonl")], stdout=log, stderr=log, start_new_session=True
        )
    # Written before the server is ready, so that `down` can stop one that never gets there
    run.state_file.write_text(json.dumps({"pid": process.pid, "url": ""}))
    deadline = time.monotonic() + STARTUP_SECONDS
    while time.monotonic() < deadline and process.poll() is None:
        lines = output.read_text().splitlines()
        if lines and lines[0].startswith("{"):
            url = json.loads(lines[0])["url"]
            if _identity(url):
                run.state_file.write_text(json.dumps({"pid": process.pid, "url": url}))
                return
        time.sleep(0.05)
    process.kill()
    process.wait()
    raise RuntimeError(f"the server didn't start:\n{output.read_text()}")


def up() -> int:
    run = Run(pathlib.Path(tempfile.mkdtemp(prefix=PREFIX)).resolve())
    # A user's code is next to the user's client, so the journeys can import what the CLI generates
    shutil.copytree(JOURNEYS, run.project, ignore=CACHES)
    run.evidence.mkdir()
    try:
        _uv("build", "--wheel", "--out-dir", str(run.wheels))
        wheel = next(run.wheels.glob("*.whl"))
        _uv("venv", "--python", sys.executable, str(run.venv))
        packages = [f"clientele[cli] @ {wheel.as_uri()}", "mypy", "ty"]
        _uv("pip", "install", "--python", str(run.venv), *packages)
        _start_server(run)
    except RuntimeError as error:
        shutil.rmtree(run.root)
        sys.exit(f"up failed: {error}")
    print(run.root)
    return 0


def _package_files(package: pathlib.Path) -> dict[str, bytes]:
    return {
        path.relative_to(package).as_posix(): path.read_bytes()
        for path in package.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


def doctor(run: Run) -> int:
    find = "import clientele, pathlib; print(pathlib.Path(clientele.__file__).parent)"
    located = subprocess.run(
        [str(run.venv / "bin/python"), "-c", find], cwd=run.project, env=run.environment, capture_output=True, text=True
    )
    package = pathlib.Path(located.stdout.strip())
    installed = located.returncode == 0 and package.is_relative_to(run.venv)
    current = installed and _package_files(package) == _package_files(REPO_ROOT / "clientele")
    identity = _identity(run.state["url"])
    checks = {
        "clientele is imported from the installed wheel": installed,
        "the wheel has the current code of this checkout (if not: `down`, then `up`)": current,
        "the server answers, and belongs to this run": identity == {"run_id": run.root.name, "pid": run.state["pid"]},
    }
    for check, passed in checks.items():
        print(f"{'ok  ' if passed else 'FAIL'} {check}")
    print(f"     TARGET_URL={run.state['url']}")
    return 0 if all(checks.values()) else 1


def execute(run: Run, name: str, command: list[str]) -> int:
    """Run a command in the project, show its output, and keep a transcript as evidence."""
    completed = subprocess.run(command, cwd=run.project, env=run.environment, capture_output=True, text=True)
    transcript = (
        f"$ {shlex.join(command)}\n--- stdout\n{completed.stdout}--- stderr\n{completed.stderr}"
        f"--- exit code {completed.returncode}\n"
    )
    # A repeated name gets a new transcript, so a retry never hides the run before it
    count = len(list(run.evidence.glob(f"{name}.*.txt"))) + 1
    path = run.evidence / f"{name}.{count}.txt"
    path.write_text(transcript, encoding="utf-8")
    print(f"{transcript}--- saved to {path}")
    return completed.returncode


def down(run: Run) -> int:
    pid, url = run.state["pid"], run.state["url"]
    # The pid alone isn't proof: the system can give it to another process after ours ends
    if _identity(url) == {"run_id": run.root.name, "pid": pid}:
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 5
        while _identity(url) and time.monotonic() < deadline:
            time.sleep(0.05)
        if _identity(url):
            sys.exit(f"the server (pid {pid}) didn't stop, so nothing was removed")
    shutil.copytree(run.project, run.evidence / "project", ignore=CACHES, dirs_exist_ok=True)
    for directory in (run.project, run.venv, run.wheels):
        shutil.rmtree(directory)
    run.state_file.unlink()
    print(f"stopped. Evidence: {run.evidence}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("up", help="build and install the wheel, start the server, print RUN")
    commands.add_parser("doctor", help="check that a run is worth driving").add_argument("run")
    runner = commands.add_parser("exec", help="run a command in the project, and save its transcript")
    runner.add_argument("run")
    runner.add_argument("name", help="the transcript's name, e.g. `generate`")
    runner.add_argument("argv", nargs=argparse.REMAINDER, metavar="-- COMMAND")
    commands.add_parser("down", help="stop the server, and remove everything but the evidence").add_argument("run")

    args = parser.parse_args()
    if args.command == "up":
        return up()
    run = Run.open(args.run)
    if args.command == "doctor":
        return doctor(run)
    if args.command == "down":
        return down(run)
    command = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
    if not command:
        parser.error("exec needs a command after --")
    return execute(run, args.name, command)


if __name__ == "__main__":
    sys.exit(main())

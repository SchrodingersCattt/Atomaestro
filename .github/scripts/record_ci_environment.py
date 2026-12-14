"""Write the resolved interpreter, MolCrysKit revision, and toolchain.

The script is diagnostic. A missing optional tool is recorded as null.
It does not skip tests and it does not change their results.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, distribution, version
from pathlib import Path


def _molcrys() -> dict[str, object]:
    try:
        dist = distribution("molcrys-kit")
    except PackageNotFoundError:
        return {"installed": False}
    raw = dist.read_text("direct_url.json")
    direct = json.loads(raw) if raw else None
    return {
        "installed": True,
        "version": version("molcrys-kit"),
        "direct_url": direct,
    }


def _actual_os() -> dict[str, str | None]:
    """Read the machine OS. This is not the workflow runner label."""
    release: dict[str, str] = {}
    path = Path("/etc/os-release")
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            release[key] = value.strip().strip('"')
    return {
        "system": platform.system(),
        "release": platform.release(),
        "platform": platform.platform(),
        "id": release.get("ID"),
        "version_id": release.get("VERSION_ID"),
        "pretty_name": release.get("PRETTY_NAME") or platform.platform(),
    }


def _chrome_executable() -> tuple[str | None, str]:
    """The binary the browser tests launch, not whichever Chrome is first on PATH."""
    configured = os.environ.get("MATTERVIS_CHROME_PATH")
    if configured:
        return configured, "MATTERVIS_CHROME_PATH"
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found, "PATH"
    return None, "missing"


def _launched_browser_version(executable: str) -> str | None:
    """Playwright ``browser.version()`` for the executable the tests start.

    Only the Camera WebGL job asks for this. A missing Playwright install
    leaves the field empty instead of failing the diagnostic.
    """
    if os.environ.get("MATTERVIS_RECORD_BROWSER_VERSION") != "1":
        return None
    script = """
const { chromium } = require("playwright-core");
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.MATTERVIS_CHROME_PATH,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  process.stdout.write(browser.version());
  await browser.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""
    try:
        completed = subprocess.run(
            ["node", "-e", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "MATTERVIS_CHROME_PATH": executable},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    text = (completed.stdout or "").strip()
    return text or None


def _chrome_launch() -> dict[str, str | None]:
    executable, source = _chrome_executable()
    version = _tool_version([executable, "--version"]) if executable and Path(executable).is_file() else None
    browser_version = _launched_browser_version(executable) if executable and Path(executable).is_file() else None
    return {
        "executable": executable,
        "source": source,
        "version": version,
        "browser_version": browser_version,
    }


def _tool_version(command: list[str]) -> str | None:
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    text = (completed.stdout or completed.stderr).strip()
    if not text:
        return None
    return text.splitlines()[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="ci-diagnostics")
    parser.add_argument(
        "--expected-runner",
        required=True,
        help="runs-on label declared by the calling workflow",
    )
    args = parser.parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    attempt_raw = os.environ.get("GITHUB_RUN_ATTEMPT")
    attempt = int(attempt_raw) if attempt_raw and attempt_raw.isdigit() else None
    note = (
        "run_attempt greater than 1 is a rerun recovery, not a clean "
        "first-attempt success. A cancelled workflow is concurrency "
        "cancel-in-progress, not a test flake."
    )
    chrome_launch = _chrome_launch()
    payload = {
        "python": sys.version,
        "platform": platform.platform(),
        "actual_os": _actual_os(),
        "molcrys_kit": _molcrys(),
        "node": _tool_version(["node", "--version"]),
        "chrome": chrome_launch["version"],
        "chrome_launch": chrome_launch,
        "declared": {
            "node": os.environ.get("CI_NODE_VERSION"),
            "chrome": os.environ.get("CI_CHROME_VERSION"),
            "playwright_core": os.environ.get("CI_PLAYWRIGHT_CORE"),
            "pip": os.environ.get("CI_PIP_VERSION"),
            "runner": args.expected_runner,
        },
        "github": {
            "workflow": os.environ.get("GITHUB_WORKFLOW"),
            "run_id": os.environ.get("GITHUB_RUN_ID"),
            "run_attempt": attempt,
            "event_name": os.environ.get("GITHUB_EVENT_NAME"),
            "ref": os.environ.get("GITHUB_REF"),
            "sha": os.environ.get("GITHUB_SHA"),
            "first_attempt": None if attempt is None else attempt == 1,
        },
        "note": note,
    }
    (output_dir / "ci-environment.json").write_text(
        json.dumps(payload, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_dir / "ci-attempt.json").write_text(
        json.dumps(
            {
                "run_id": payload["github"]["run_id"],
                "run_attempt": attempt,
                "first_attempt": payload["github"]["first_attempt"],
                "event_name": payload["github"]["event_name"],
                "note": note,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    freeze = subprocess.run(
        [sys.executable, "-m", "pip", "freeze"],
        check=False,
        capture_output=True,
        text=True,
    )
    freeze_text = freeze.stdout if freeze.returncode == 0 else freeze.stderr
    (output_dir / "ci-freeze.txt").write_text(freeze_text or "", encoding="utf-8")


if __name__ == "__main__":
    main()

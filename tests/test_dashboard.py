"""End-to-end checks of the loopback dashboard against genuine QCoDeS data."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib import request
from urllib.parse import parse_qs, urlsplit

import pytest

from examples.make_example import make_example

ROOT = Path(__file__).resolve().parents[1]


def _wait_for(item, *, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = item()
        if result:
            return result
        time.sleep(0.025)
    return None


@contextmanager
def _running_dashboard(root):
    temp = root / "temp"
    temp.mkdir()
    log = root / "launch.txt"
    env = {
        **os.environ,
        "TMPDIR": str(temp),
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
    }
    with log.open("wb") as output:
        server = subprocess.Popen(
            [sys.executable, "-m", "qexport_audit", "dashboard", "--port", "0"],
            cwd=root,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            found = _wait_for(
                lambda: re.search(r"https?://\S+#launch=[^\s]+", log.read_text()),
                seconds=15,
            )
            assert found, f"Dashboard did not start (exit={server.poll()}): {log.read_text()}"
            parsed = urlsplit(found.group())
            assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            assert parsed.port
            token = parse_qs(parsed.fragment)["launch"][0]
            site = f"{parsed.scheme}://{parsed.netloc}"
            yield site, token, temp
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)


@pytest.fixture(scope="module")
def dashboard(tmp_path_factory):
    with _running_dashboard(tmp_path_factory.mktemp("dashboard")) as running:
        yield running


def _post(site, route, body, *, key=None, content_type="application/json"):
    if content_type == "application/json":
        body = json.dumps(body, allow_nan=False).encode("utf-8")
    headers = {"Content-Type": content_type, "Origin": site}
    if key is not None:
        headers["X-QExport-Key"] = key
    # Do not use machine proxy settings, even if this test is run in a managed lab.
    opener = request.build_opener(request.ProxyHandler({}))
    with opener.open(request.Request(site + route, data=body, headers=headers), timeout=15) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "application/json"
        return json.load(response)


@pytest.fixture(scope="module")
def session(dashboard):
    site, token, _ = dashboard
    response = _post(site, "/api/session", {"launch": token})
    assert isinstance(response["key"], str) and response["key"]
    return response["key"]


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    folder = tmp_path_factory.mktemp("dashboard-synthetic")
    run_id = make_example(folder)
    return folder, run_id


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    ("case", "status", "count_name", "count"),
    (
        ("correct", "pass", "matched", 5),
        ("wrong", "discrepancy", "changed_value", 4),
        ("missing", "discrepancy", "missing_observation", 1),
        ("repeat", "inconclusive", "ambiguous_repeated_coordinate", 1),
    ),
)
def test_dashboard_demo_uses_real_audit(dashboard, session, case, status, count_name, count):
    site, _, _ = dashboard
    report = _post(site, "/api/demo", {"case": case}, key=session)
    assert report["status"] == status
    assert report["demo"] is True
    assert report["series"][0]["counts"][count_name] == count


@pytest.mark.parametrize(
    ("filename", "status", "count_name", "count"),
    (
        ("correct_reordered.nc", "pass", "matched", 5),
        ("wrong_association.nc", "discrepancy", "changed_value", 4),
    ),
)
def test_dashboard_audits_upload_without_retaining_experiment_files(
    dashboard, session, example, filename, status, count_name, count
):
    site, _, temp = dashboard
    folder, run_id = example
    db, export, contract = folder / "runs.db", folder / filename, folder / "contract.json"
    before = {path.name: _digest(path) for path in folder.iterdir()}
    temp_before = sorted(temp.rglob("*"))
    db_bytes, export_bytes = db.read_bytes(), export.read_bytes()
    manifest = json.dumps(
        {
            "run_id": run_id,
            "db_size": len(db_bytes),
            "export_size": len(export_bytes),
            "snapshot": True,
            "details": False,
            "contract": json.loads(contract.read_text()),
        },
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    body = struct.pack(">I", len(manifest)) + manifest + db_bytes + export_bytes
    report = _post(
        site,
        "/api/audit",
        body,
        key=session,
        content_type="application/x-qexport-audit",
    )
    assert report["status"] == status
    assert report["demo"] is False
    assert report["run_id"] == run_id
    assert report["series"][0]["counts"][count_name] == count
    assert _wait_for(lambda: sorted(temp.rglob("*")) == temp_before, seconds=2)
    assert {path.name: _digest(path) for path in folder.iterdir()} == before


@pytest.mark.skipif(
    not os.environ.get("QEXPORT_TEST_CHROMIUM"),
    reason="set QEXPORT_TEST_CHROMIUM to run the optional real-browser smoke test",
)
def test_dashboard_browser_flow(example, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    folder, run_id = example
    before = {path.name: _digest(path) for path in folder.iterdir()}
    with _running_dashboard(tmp_path) as (site, token, temp), playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.environ["QEXPORT_TEST_CHROMIUM"],
            headless=True,
            args=["--disable-gpu"],
        )
        try:
            context = browser.new_context(
                viewport={"width": 1280, "height": 900},
                accept_downloads=True,
                service_workers="block",
            )
            page = context.new_page()
            page.set_default_timeout(8000)
            errors, requests, offsite = [], [], []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def loopback_only(route):
                url = route.request.url
                parsed = urlsplit(url)
                requests.append((route.request.method, parsed.path))
                if f"{parsed.scheme}://{parsed.netloc}" == site:
                    route.continue_()
                else:
                    offsite.append(url)
                    route.abort()

            context.route("**/*", loopback_only)
            page.goto(f"{site}/#launch={token}", wait_until="networkidle")
            playwright.expect(page.locator("#workspace")).to_be_visible()
            assert not urlsplit(page.url).fragment
            assert page.evaluate("localStorage.length === 0 && sessionStorage.length === 0")

            page.locator("#demo-case").select_option("wrong")
            page.locator("#run-demo").click()
            playwright.expect(page.locator("#results-title")).to_have_text("Discrepancy")
            playwright.expect(page.get_by_text("Changed values", exact=True)).to_be_visible()
            playwright.expect(page.get_by_text("Show example coordinate keys")).to_be_visible()

            page.locator("#db-file").set_input_files(folder / "runs.db")
            page.locator("#export-file").set_input_files(folder / "correct_reordered.nc")
            page.locator("#run-id").fill(str(run_id))
            page.locator("#snapshot").check()
            page.locator("#source-measurement").fill("signal")
            page.locator("#export-measurement").fill("signal")
            page.locator("[name=source-axis]").fill("voltage")
            page.locator("[name=export-axis]").fill("voltage")
            page.locator("#run-audit").click()
            playwright.expect(page.locator("#results-title")).to_have_text("Passed")
            playwright.expect(page.get_by_text("Matched observations", exact=True)).to_be_visible()

            page.set_viewport_size({"width": 390, "height": 844})
            page.locator("#export-file").set_input_files(folder / "wrong_association.nc")
            # The preceding green report was for different input files.
            playwright.expect(page.locator("#results")).to_be_hidden()
            page.locator("#contract-mode").select_option("json")
            page.locator("#contract-file").set_input_files(folder / "contract.json")
            page.locator("#run-audit").click()
            playwright.expect(page.locator("#results-title")).to_have_text("Discrepancy")
            playwright.expect(page.get_by_text("Show example coordinate keys")).to_have_count(0)
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")

            with page.expect_download() as download:
                page.locator("#download").click()
            saved = json.loads(download.value.path().read_text(encoding="utf-8"))
            assert saved["demo"] is False
            assert saved["status"] == "discrepancy"
            assert saved["series"][0]["counts"]["changed_value"] == 4
            assert not saved["series"][0].get("examples")
            assert page.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
            assert requests.count(("POST", "/api/session")) == 1
            assert requests.count(("POST", "/api/demo")) == 1
            assert requests.count(("POST", "/api/audit")) == 2
            assert not offsite
            assert not errors
        finally:
            browser.close()
        assert list(temp.iterdir()) == []
    assert {path.name: _digest(path) for path in folder.iterdir()} == before

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


BASE = "http://127.0.0.1:8100"
ARTIFACTS = Path("qa-evidence")
ARTIFACTS.mkdir(exist_ok=True)
RESULTS = []
ERRORS = []


@contextmanager
def server(data_dir):
    settings = {
        key: value for key, value in os.environ.items()
        if not key.startswith("ORDERFLOW_MODEL_")
    }
    settings["ORDERFLOW_DATA_DIR"] = str(data_dir)
    with (ARTIFACTS / "server.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [".venv/bin/python", "-m", "uvicorn", "orderflow.api:app",
             "--host", "127.0.0.1", "--port", "8100"],
            env=settings, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            stop = monotonic() + 25
            while monotonic() < stop and process.poll() is None:
                try:
                    with urlopen(BASE, timeout=1) as response:
                        if response.status == 200:
                            break
                except URLError:
                    sleep(.25)
            else:
                raise RuntimeError("OrderFlow did not become ready. See server.log.")
            yield
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def observe(page, label):
    page.on("pageerror", lambda error: ERRORS.append(f"{label}: {error}"))
    page.on("console", lambda message: (
        ERRORS.append(f"{label} console {message.type}: {message.text}")
        if message.type in ("error", "warning") else None
    ))
    page.on("response", lambda response: (
        ERRORS.append(f"{label} HTTP {response.status}: {response.url}")
        if response.status >= 400 else None
    ))


def layout(page, label):
    assert page.url == BASE + "/"
    expect(page).to_have_title("OrderFlow-Agent · 售后流程演练")
    expect(page.get_by_role("heading", name="售后流程演练")).to_be_visible()
    expect(page.get_by_role("button", name="开始演练")).to_be_visible()
    expect(page.locator("vite-error-overlay, nextjs-portal, #webpack-dev-server-client-overlay")).to_have_count(0)
    dimensions = page.evaluate("() => ({viewport: innerWidth, document: document.documentElement.scrollWidth})")
    assert dimensions["document"] <= dimensions["viewport"], (label, dimensions)
    RESULTS.append(f"{label}: correct URL and title, visible UI, no overlay or horizontal overflow")


def state(page, label, count):
    expect(page.locator("#case-status")).to_have_text(label)
    expect(page.locator("#refund-count")).to_have_text(str(count))
    expect(page.locator("#error")).to_be_hidden()


def start(page, scenario):
    page.locator("#scenario").select_option(scenario)
    page.get_by_role("button", name="开始演练").click()


def evidence(page, name, full=True):
    page.screenshot(path=str(ARTIFACTS / name), full_page=full)


def desktop(page):
    observe(page, "desktop")
    page.goto(BASE)
    layout(page, "desktop 1440x1000")
    evidence(page, "01-desktop-initial.png", full=False)

    start(page, "eligible")
    state(page, "等待人工确认", 0)
    expect(page.locator("#amount")).to_contain_text("129.00")
    expect(page.locator("#shipping")).to_have_text("未发货")
    expect(page.locator("#evidence")).to_contain_text("refund-cn@18#R001")
    expect(page.locator("#quote-proof")).to_be_visible()
    evidence(page, "02-desktop-approval.png")
    page.get_by_role("button", name="确认退款").click()
    state(page, "退款已核对", 1)
    expect(page.locator("#operation-id")).not_to_be_empty()
    expect(page.get_by_role("button", name="确认退款")).to_be_hidden()
    RESULTS.append("eligible: evidence and approval visible, 0 refunds before approval, 1 after")

    start(page, "eligible")
    state(page, "等待人工确认", 0)
    page.get_by_role("button", name="拒绝退款").click()
    state(page, "退款已拒绝", 0)
    RESULTS.append("reject: 0 refunds and no approval button after rejection")
    expect(page.get_by_role("button", name="确认退款")).to_be_hidden()

    for scenario, label in (
        ("missing_evidence", "待补充证据"),
        ("conflict_evidence", "待补充证据"),
        ("already_refunded", "退款已入账"),
        ("shipped", "未达到退款条件"),
        ("permission_denied", "权限不足"),
        ("threshold_boundary", "未达到退款条件"),
        ("preorder", "未达到退款条件"),
    ):
        start(page, scenario)
        state(page, label, 0)
        expect(page.get_by_role("button", name="确认退款")).to_be_hidden()
        if scenario == "permission_denied":
            expect(page.locator("#order-facts")).to_be_hidden()
        RESULTS.append(f"{scenario}: {label}, 0 refunds")

    start(page, "expired_approval")
    state(page, "等待人工确认", 0)
    page.get_by_role("button", name="确认退款").click()
    state(page, "确认已过期", 0)
    RESULTS.append("expired quote: no refund")
    start(page, "response_timeout_uncommitted")
    state(page, "等待人工确认", 0)
    page.get_by_role("button", name="确认退款").click()
    state(page, "待对账", 0)
    page.get_by_role("button", name="查询退款状态").click()
    state(page, "已核对，未入账", 0)
    RESULTS.append("before-commit timeout: no refund and no blind retry")

    page.locator("#request").fill("这笔订单发货了吗")
    start(page, "eligible")
    state(page, "查单完成", 0)
    expect(page.locator("#trace")).to_contain_text("查询订单")
    RESULTS.append("order status: read-only intent, 0 refunds")
    page.locator("#request").fill("你好")
    start(page, "eligible")
    state(page, "待澄清请求", 0)
    RESULTS.append("ambiguous intent: clarification shown")


def mobile(page):
    observe(page, "mobile")
    page.goto(BASE)
    layout(page, "mobile 390x844")
    start(page, "response_timeout")
    expect(page.locator("#approve")).to_be_in_viewport()
    expect(page.locator("#case-heading")).to_be_focused()
    state(page, "等待人工确认", 0)
    page.get_by_role("button", name="确认退款").click()
    state(page, "待对账", 1)
    expect(page.locator("#reconcile")).to_be_in_viewport()
    expect(page.locator("#case-heading")).to_be_focused()
    operation = page.locator("#operation-id").text_content()
    run = page.locator("#run-id").text_content()
    assert operation and run
    evidence(page, "03-mobile-pending.png")
    page.reload()
    state(page, "待对账", 1)
    expect(page.locator("#run-id")).to_have_text(run)
    expect(page.locator("#operation-id")).to_have_text(operation)
    page.get_by_role("button", name="查询退款状态").click()
    state(page, "退款已核对", 1)
    expect(page.locator("#operation-id")).to_have_text(operation)
    expect(page.locator("#trace")).to_contain_text("reconcile_refund")
    layout(page, "mobile after reconciliation")
    evidence(page, "04-mobile-settled.png")
    RESULTS.append("response timeout: pending after provider effect, refresh restores same run, reconcile preserves exactly 1 refund")


def main():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as data_dir, server(data_dir), sync_playwright() as browser_api:
        browser = browser_api.chromium.launch()
        print(f"Chromium {browser.version}", flush=True)
        for label, check, width, height in (
            ("desktop", desktop, 1440, 1000),
            ("mobile", mobile, 390, 844),
        ):
            page = browser.new_page(viewport={"width": width, "height": height},
                                    is_mobile=label == "mobile", has_touch=label == "mobile",
                                    locale="zh-CN")
            try:
                check(page)
            except Exception as exception:
                evidence(page, f"failure-{label}.png")
                ERRORS.append(f"{label}: {exception}")
            finally:
                page.close()
        browser.close()
    report = {"checks": RESULTS, "errors": ERRORS}
    (ARTIFACTS / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, indent=2, ensure_ascii=False), flush=True)
    if ERRORS:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

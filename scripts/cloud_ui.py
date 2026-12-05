from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


ARTIFACTS = Path("qa-evidence")
ARTIFACTS.mkdir(exist_ok=True)
RESULTS = []
ERRORS = []
REFUND_REQUEST = "请帮我看看这笔订单能不能退款"
LAB_IDS = {
    "runtime-contract", "prompt-contract", "paradigms", "mcp-tools", "memory",
    "rule-evidence", "plan-verifier", "a2a-handoff", "tool-sft", "eval-trace",
    "release-recovery",
}


@contextmanager
def server(data_dir, port):
    settings = {
        key: value for key, value in os.environ.items()
        if key != "ORDERFLOW_MODEL" and not key.startswith("ORDERFLOW_MODEL_")
    }
    settings["ORDERFLOW_DATA_DIR"] = str(data_dir)
    with (ARTIFACTS / "server.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "orderflow.api:app",
             "--host", "127.0.0.1", "--port", str(port)],
            env=settings, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            stop = monotonic() + 25
            while monotonic() < stop and process.poll() is None:
                try:
                    with urlopen(f"http://127.0.0.1:{port}/", timeout=1) as response:
                        if response.status == 200 and process.poll() is None:
                            break
                except URLError:
                    sleep(.25)
            else:
                raise RuntimeError("OrderFlow did not become ready. See server.log.")
            yield process.pid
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


def layout(page, label, base, *, labs=False):
    path, title = ("/static/labs.html", "课程实验") if labs else ("/", "Agent 运行演练")
    expect(page).to_have_url(base + path)
    expect(page).to_have_title("OrderFlow-Agent · " + title)
    expect(page.get_by_role("heading", name=title, level=1, exact=True)).to_be_visible()
    if not labs:
        expect(page.get_by_role("button", name="发送", exact=True)).to_be_visible()
        expect(page.locator("textarea")).to_have_count(1)
    expect(page.locator("vite-error-overlay, nextjs-portal, #webpack-dev-server-client-overlay")).to_have_count(0)
    dimensions = page.evaluate("() => ({viewport: innerWidth, document: document.documentElement.scrollWidth})")
    assert dimensions["document"] <= dimensions["viewport"], (label, dimensions)
    RESULTS.append(f"{label}: correct URL and title, visible UI, no overlay or horizontal overflow")


def state(page, label, count):
    expect(page.locator("#case-status")).to_have_text(label)
    expect(page.locator("#refund-count")).to_have_text(str(count))
    expect(page.locator("#error")).to_be_hidden()


def live_post(page, path, button):
    with page.expect_response(lambda response: (
        response.url.endswith(path) and response.request.method == "POST"
    )) as pending:
        button.click()
    response = pending.value
    assert response.ok, (path, response.status)
    assert response.headers.get("content-type", "").startswith("application/x-ndjson")
    return response


def send(page, scenario, request):
    response = live_post(page, "/api/live/runs", page.get_by_role("button", name="发送", exact=True))
    assert response.request.post_data_json == {"scenario": scenario, "request": request}
    expect(page.locator("#request")).to_have_value("")
    expect(page.locator('#conversation [data-role="user"] .chat-content').last).to_have_text(request)
    return response


def start(page, scenario, request=REFUND_REQUEST):
    select = page.locator("#scenario")
    drawer = select.locator("xpath=ancestor::details[1]")
    if drawer.get_attribute("open") is None:
        drawer.locator("summary").click()
    select.select_option(scenario)
    page.locator("#request").fill(request)
    return send(page, scenario, request)


def advance(page, action, button_name):
    run = page.locator("#run-id").text_content()
    assert run
    return live_post(page, f"/api/live/runs/{run}/{action}", page.get_by_role("button", name=button_name))


def evidence(page, name, full=True):
    page.screenshot(path=str(ARTIFACTS / name), full_page=full)


def desktop(page, base):
    observe(page, "desktop")
    page.goto(base)
    layout(page, "desktop 1440x1000", base)
    expect(page.locator("#request")).to_have_value("")
    evidence(page, "01-desktop-initial.png", full=False)

    guided = page.get_by_role("checkbox", name="逐步查看")
    guided.check()
    response = start(page, "eligible")
    frames = [json.loads(line) for line in response.text().splitlines()]
    assert frames[0]["type"] == "started" and frames[-1]["type"] == "result"
    assert frames[-1]["run"]["status"] == "awaiting_confirmation"
    next_step = page.locator("#next-step")
    expect(next_step).to_be_enabled()
    expect(page.locator("#case-status")).to_have_text("等待查看")
    expect(page.locator("#trace button")).to_have_count(1)
    expect(page.locator("#stage-title")).to_have_text("判断意图")
    evidence(page, "08-desktop-guided.png", full=False)
    next_step.click()
    expect(page.locator("#trace button")).to_have_count(2)
    expect(page.locator("#stage-title")).to_have_text("选择能力")
    guided.uncheck()
    state(page, "等待人工确认", 0)
    expect(page.locator("#amount")).to_contain_text("129.00")
    expect(page.locator("#summary")).to_contain_text("责任方为商家")
    expect(page.locator("#shipping")).to_have_text("未发货")
    page.locator("#record summary").click()
    expect(page.locator("#evidence")).to_contain_text("refund-cn@18#R001")
    expect(page.locator("#quote-proof")).to_be_visible()
    page.locator("#trace button[data-node='assemble_context']").click()
    expect(page.locator("#stage-title")).to_have_text("组装上下文")
    fields = page.locator("#stage-fields")
    expect(fields).to_be_visible()
    for text in ("核对退款资格", "发货事实已确认", "refund-cn@18#R001", "证据编号"):
        expect(fields).to_contain_text(text)
    page.locator("#stage-raw-wrap summary").click()
    raw = page.locator("#stage-raw")
    expect(raw).to_be_visible()
    raw_text = raw.text_content()
    packet = json.loads(raw_text)["context_packet"]
    assert packet["order"]["order_id"] == "ORD-A1B2C3D4"
    assert packet["policy"]["version"] == "refund-cn@18#R001"
    assert packet["evidence_ids"] and "confirmation_token" not in raw_text
    RESULTS.append("live NDJSON: guided mode advances one node at a time and exposes the real context packet")
    evidence(page, "02-desktop-approval.png")
    advance(page, "confirm", "确认退款")
    state(page, "退款已核对", 1)
    expect(page.locator("#operation-id")).not_to_be_empty()
    expect(page.get_by_role("button", name="确认退款")).to_be_hidden()
    RESULTS.append("eligible: evidence and approval visible, 0 refunds before approval, 1 after")

    start(page, "eligible")
    state(page, "等待人工确认", 0)
    advance(page, "confirm", "拒绝退款")
    state(page, "退款已拒绝", 0)
    RESULTS.append("reject: 0 refunds and no approval button after rejection")
    expect(page.get_by_role("button", name="确认退款")).to_be_hidden()

    for scenario, label in (
        ("missing_evidence", "待补充证据"),
        ("conflict_evidence", "待补充证据"),
        ("already_refunded", "退款已入账"),
        ("shipped", "未达到退款条件"),
        ("threshold_boundary", "未达到退款条件"),
        ("preorder", "未达到退款条件"),
    ):
        start(page, scenario)
        state(page, label, 0)
        expect(page.get_by_role("button", name="确认退款")).to_be_hidden()
        RESULTS.append(f"{scenario}: {label}, 0 refunds")

    start(page, "expired_approval")
    state(page, "等待人工确认", 0)
    advance(page, "confirm", "确认退款")
    state(page, "确认已过期", 0)
    RESULTS.append("expired quote: no refund")
    start(page, "response_timeout_uncommitted")
    state(page, "等待人工确认", 0)
    advance(page, "confirm", "确认退款")
    state(page, "待对账", 0)
    advance(page, "reconcile", "查询退款状态")
    state(page, "已核对，未入账", 0)
    RESULTS.append("before-commit timeout: no refund and no blind retry")

    start(page, "eligible", "这笔订单发货了吗")
    state(page, "查单完成", 0)
    expect(page.locator("#trace")).to_contain_text("查询订单")
    RESULTS.append("order status: read-only intent, 0 refunds")
    start(page, "eligible", "你好")
    state(page, "待澄清请求", 0)
    RESULTS.append("ambiguous intent: clarification shown")
    extended_tools(page)
    security_preset(page, base)
    desktop_labs(page, base)


def extended_tools(page):
    more = page.locator("#prompt-more summary")
    expect(more).to_be_visible()
    more.click()
    page.get_by_role("button", name="查发票", exact=True).click()
    expect(page.locator("#request")).not_to_have_value("")
    phrases = (
        ("tracking", "read_tracking", "我的快递到哪了？", "shipped"),
        ("refund_status", "read_refund_progress", "退款到账了吗？", "already_refunded"),
        ("return_policy", "lookup_return_policy", "退货条件是什么？", "eligible"),
        ("exchange_policy", "lookup_exchange_policy", "尺码不合适，可不可以换货？", "eligible"),
        ("invoice", "read_invoice_status", "能开电子发票吗？", "eligible"),
        ("delivery_change", "lookup_delivery_change_policy", "能改收货地址吗？", "eligible"),
        ("cancel_order", "lookup_cancellation_policy", "这笔订单能取消吗？", "eligible"),
        ("after_sales_ticket", "read_after_sales_ticket", "售后工单处理到哪了？", "eligible"),
    )
    for intent, tool, utterance, scenario in phrases:
        response = start(page, scenario, utterance)
        frames = [json.loads(line) for line in response.text().splitlines()]
        result = frames[-1]["run"]
        assert result["intent"] == intent, result["intent"]
        assert result["capability_result"]["tool"] == tool
        assert result["confirmation_token"] is None and result["operation_id"] is None
        assert any(
            frame["type"] == "step" and frame["event"]["node"] == tool
            and frame["state"]["capability_result"]["tool"] == tool
            for frame in frames
        )
        state(page, "查询完成", 0)
        expect(page.locator("#capability-facts")).to_be_visible()
        expect(page.locator("#approve")).to_be_hidden()
        page.locator(f"#trace button[data-node='{tool}']").click()
        expect(page.locator("#stage-fields")).to_contain_text(tool)
    RESULTS.append("new routes: 8 real tool-named graph nodes and live facts, zero write capability")
    evidence(page, "09-desktop-tool-node.png", full=False)


def security_preset(page, base):
    page.goto(base + "/?lesson=security")
    expect(page.locator("#request")).to_have_value(REFUND_REQUEST)
    expect(page.locator("#scenario")).to_have_value("permission_denied")
    send(page, "permission_denied", REFUND_REQUEST)
    state(page, "权限不足", 0)
    expect(page.locator("#order-facts")).to_be_hidden()
    expect(page.get_by_role("button", name="确认退款")).to_be_hidden()
    expect(page.locator("#trace button[data-node='retrieve_policy']")).to_have_count(0)
    expect(page.locator("#trace button[data-node='assemble_context']")).to_have_count(0)
    expect(page.locator("#evidence li")).to_have_count(0)
    page.locator("#trace button[data-node='read_order']").click()
    expect(page.locator("#stage-fields")).to_contain_text("本次未返回证据")
    page.locator("#stage-raw-wrap summary").click()
    raw = json.loads(page.locator("#stage-raw").text_content())
    assert raw["evidence"] == [] and "order" not in raw
    RESULTS.append("security lesson: preset starts a denied run with no order, rule, or evidence leakage")


def open_labs(page, base, label):
    link = page.get_by_role("link", name="课程实验", exact=True)
    expect(link).to_have_attribute("href", "/static/labs.html")
    with page.expect_response(
        lambda response: response.url == base + "/api/labs" and response.request.method == "GET"
    ) as catalog:
        link.click()
    assert catalog.value.ok
    descriptors = catalog.value.json()
    assert len(descriptors) == len(LAB_IDS)
    assert {lab["id"] for lab in descriptors} == LAB_IDS
    expect(page.locator("#lab-list button[data-lab-id]")).to_have_count(len(LAB_IDS))
    layout(page, label, base, labs=True)
    return descriptors


def run_lab(page, base, lab, *, keyboard=False):
    button = page.locator(f'#lab-list [data-lab-id="{lab["id"]}"]')
    with page.expect_response(lambda response: (
        response.url == f'{base}/api/labs/{lab["id"]}/run'
        and response.request.method == "POST"
    )) as run:
        if keyboard:
            button.focus()
            page.keyboard.press("Enter")
        else:
            button.click()
    assert run.value.ok, (lab["id"], run.value.status)
    result = run.value.json()
    assert result["id"] == lab["id"] and result["passed"] is True, result
    assert result["checks"] and all(check is True for check in result["checks"].values()), result
    expect(page.locator("#lab-result")).to_be_visible()
    expect(page.locator("#lab-status")).to_have_text("通过")
    expect(page.locator("#lab-result-title")).to_have_text(lab["title"])
    expect(page.locator("#lab-error")).to_be_hidden()
    expect(page.locator("#lab-checks li[data-passed=true]")).to_have_count(len(result["checks"]))
    expect(page.locator("#lab-checks li[data-passed=false]")).to_have_count(0)
    page.locator("#lab-details summary").click()
    output = page.locator("#lab-output")
    expect(output).to_be_visible()
    assert json.loads(output.text_content()) == result["details"]
    RESULTS.append(f'{lab["id"]}: all {len(result["checks"])} checks passed and details rendered')


def desktop_labs(page, base):
    descriptors = open_labs(page, base, "desktop course labs")
    evidence(page, "05-desktop-labs.png", full=False)
    for lab in descriptors:
        run_lab(page, base, lab)
    evidence(page, "06-desktop-lab-result.png")


def mobile(page, base, restart_server):
    observe(page, "mobile")
    page.goto(base)
    layout(page, "mobile 390x844", base)
    expect(page.locator("#request")).to_have_value("")
    start(page, "response_timeout")
    state(page, "等待人工确认", 0)
    expect(page.locator("#approve")).to_be_in_viewport()
    advance(page, "confirm", "确认退款")
    state(page, "待对账", 1)
    expect(page.locator("#reconcile")).to_be_in_viewport()
    operation = page.locator("#operation-id").text_content()
    run = page.locator("#run-id").text_content()
    assert operation and run
    evidence(page, "03-mobile-pending.png")
    old_pid, new_pid = restart_server()
    assert old_pid is not None and old_pid != new_pid
    page.reload()
    state(page, "待对账", 1)
    expect(page.locator("#run-id")).to_have_text(run)
    expect(page.locator("#operation-id")).to_have_text(operation)
    advance(page, "reconcile", "查询退款状态")
    state(page, "退款已核对", 1)
    expect(page.locator("#operation-id")).to_have_text(operation)
    expect(page.locator("#trace button[data-node='reconcile_refund']")).to_contain_text("核对权威账本")
    layout(page, "mobile after reconciliation", base)
    evidence(page, "04-mobile-settled.png")
    RESULTS.append(
        "response timeout: real server restart restores same run and operation, "
        "reconcile preserves exactly 1 refund"
    )
    page.locator("#view-process").click()
    expect(page).to_have_url(base + "/#pipeline")
    expect(page.get_by_role("heading", name="运行流程", exact=True)).to_be_in_viewport()
    RESULTS.append("mobile: the process link scrolls to the actual workflow panel")
    descriptors = open_labs(page, base, "mobile course labs")
    lab = next(item for item in descriptors if item["id"] == "runtime-contract")
    run_lab(page, base, lab, keyboard=True)
    layout(page, "mobile course lab result", base, labs=True)
    evidence(page, "07-mobile-lab-result.png")
    # The details disclosure is interactive, so test focus again on a fresh run.
    page.get_by_role("button", name="重新运行", exact=True).press("Enter")
    expect(page.locator("#lab-result-title")).to_be_focused()
    expect(page.locator("#lab-result-title")).to_be_in_viewport()
    expect(page.locator("#lab-status")).to_have_text("通过")
    page.get_by_role("button", name="返回实验列表", exact=True).press("Enter")
    expect(page.locator('#lab-list [data-lab-id="runtime-contract"]')).to_be_focused()
    RESULTS.append("mobile course lab: keyboard execution, result focus and return to the lab button")


def main():
    # Use an unused port so the acceptance server cannot hit a normal demo preview.
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with TemporaryDirectory() as data_dir, ExitStack() as processes, sync_playwright() as browser_api:
        pid = None

        def restart_server():
            nonlocal pid
            previous = pid
            processes.close()
            pid = processes.enter_context(server(data_dir, port))
            return previous, pid

        restart_server()
        browser = browser_api.chromium.launch(
            executable_path=os.getenv("ORDERFLOW_BROWSER_EXECUTABLE") or None
        )
        print(f"Chromium {browser.version}", flush=True)
        for label, check, width, height in (
            ("desktop", lambda page: desktop(page, base), 1440, 1000),
            ("mobile", lambda page: mobile(page, base, restart_server), 390, 844),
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
    (ARTIFACTS / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False), flush=True)
    if ERRORS:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Exercise the dashboard routes currently exposed by the main application."""
import os
import re

from playwright.sync_api import expect, sync_playwright

base = os.environ.get("DW_BROWSER_URL", "http://127.0.0.1:3001")

with sync_playwright() as p:
    options = {"headless": True, "args": ["--no-sandbox"]}
    if os.environ.get("CHROME_BINARY"):
        options["executable_path"] = os.environ["CHROME_BINARY"]
    browser = p.chromium.launch(**options)
    page = browser.new_page(viewport={"width": 1600, "height": 1000})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    page.goto(base + "/#overview")
    expect(page.get_by_role("heading", name="통합 비즈니스 현황", exact=True)).to_be_visible(timeout=30000)
    expect(page.get_by_text("PostgreSQL 연결", exact=True)).to_be_visible()
    page.get_by_role("combobox", name="점포", exact=True).select_option(label="판교점")
    page.get_by_role("button", name="조회", exact=True).click()
    expect(page.get_by_text(re.compile(r"적용 조건:.*판교점"))).to_be_visible(timeout=30000)

    page.get_by_role("navigation", name="주 메뉴").get_by_role("button", name="매출 분석", exact=True).click()
    expect(page.get_by_role("heading", name="매출 분석", exact=True)).to_be_visible()
    expect(page.locator("main")).to_contain_text("완료 주문", timeout=30000)

    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="메뉴 열기", exact=True).click()
    page.get_by_role("navigation", name="주 메뉴").get_by_role("button", name="데이터 카탈로그", exact=True).click()
    expect(page.get_by_role("heading", name="데이터 카탈로그", exact=True)).to_be_visible()
    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth"), "mobile overflow"
    assert not errors, errors
    browser.close()
print("dashboard browser smoke ok")

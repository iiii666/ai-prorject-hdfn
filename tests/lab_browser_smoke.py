# AI 에이전트 랩 브라우저 스모크(demo 모드): 질문 → 승인 → 결과 표.
# 실행 전 npm start(또는 npm run dev)와 에이전트 서비스(:3002)가 떠 있어야 한다.
import os, uuid
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

base = os.environ.get('DW_BROWSER_URL', 'http://127.0.0.1:3001')
work = Path('work'); work.mkdir(exist_ok=True)
token = uuid.uuid4().hex[:6]
with sync_playwright() as p:
    options = {'headless': True, 'args': ['--no-sandbox']}
    if os.environ.get('CHROME_BINARY'): options['executable_path'] = os.environ['CHROME_BINARY']
    browser = p.chromium.launch(**options)
    page = browser.new_page(viewport={'width': 1600, 'height': 1100})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(base + '/#sqlagent')
    expect(page.get_by_role('heading', name='SQL 에이전트', exact=True)).to_be_visible(timeout=30000)
    expect(page.get_by_text('AI 에이전트 랩', exact=True)).to_be_visible()
    page.get_by_role('combobox', name='실행 모드', exact=True).select_option('demo')
    expect(page.get_by_text('샘플 시연 · 규칙 기반', exact=True)).to_be_visible()
    page.get_by_role('textbox', name='SQL 질문', exact=True).fill(f'점포별 매출 합계를 알려줘 #{token}')
    page.get_by_role('button', name='질문 실행', exact=True).click()
    card = page.get_by_role('region', name='SQL 승인')
    expect(card).to_be_visible(timeout=120000)
    expect(card).to_contain_text('lab.v_payments')
    expect(card).to_contain_text('정적 검사 통과')
    page.get_by_role('button', name='실행 승인', exact=True).click()
    table = page.get_by_role('table', name='실행 결과')
    expect(table).to_be_visible(timeout=120000)
    expect(table.locator('tbody tr')).to_have_count(3)
    answer = page.get_by_role('region', name='답변')
    expect(answer).to_contain_text('완료 주문 매출 합계', timeout=120000)
    expect(answer.locator('.lab-held')).to_have_count(0)
    expect(page.get_by_label('턴별 트레이스').locator('li')).to_have_count(5)
    page.screenshot(path=str(work / 'lab-sql-agent.png'), full_page=True)
    assert not errors, errors
    browser.close()
print('lab browser smoke ok')

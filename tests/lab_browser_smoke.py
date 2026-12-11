# AI 에이전트 랩 브라우저 스모크(demo 모드): 질문 → 승인 → 결과 표.
# 실행 전 npm start(또는 npm run dev)와 에이전트 서비스(:3002)가 떠 있어야 한다.
import os, re, uuid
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
    # 에이전트 수행 경과 시간 타이머가 생성 중에 한 번이라도 보였는지 기록한다(빨리 끝나도 놓치지 않게).
    page.evaluate('''() => { window.__sawTimer = false;
      new MutationObserver(() => { if (document.querySelector('[role=timer]')) window.__sawTimer = true; })
        .observe(document.body, { childList: true, subtree: true }); }''')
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
    assert page.evaluate('window.__sawTimer'), '에이전트 수행 중 경과 시간 타이머가 보이지 않았다'
    expect(page.get_by_label('에이전트 수행 시간')).to_have_text(re.compile(r'에이전트 수행 시간 \d+\.\d초'))
    expect(answer.get_by_label('답변 소요 시간')).to_contain_text(re.compile(r'에이전트 처리 시간 \d+\.\d초'))
    expect(page.get_by_label('턴별 트레이스').locator('li')).to_have_count(5)
    page.screenshot(path=str(work / 'lab-sql-agent.png'), full_page=True)

    # 에이전트 평가 탭(demo): 예상 비용 확인 → 평가 실행 → 점수판·사례별 결과
    page.goto(base + '/#agenteval')
    expect(page.get_by_role('heading', name='에이전트 평가', exact=True)).to_be_visible(timeout=30000)
    page.get_by_role('combobox', name='평가 모드', exact=True).select_option('demo')
    page.get_by_role('button', name='예상 비용 확인', exact=True).click()
    expect(page.get_by_text('예상 호출 115회', exact=False)).to_be_visible(timeout=30000)
    page.get_by_role('button', name='평가 실행', exact=True).click()
    # 이전 실행이 먼저 보일 수 있으므로 새 실행의 진행률이 나타났다 사라지는 것을 기다린다.
    head = page.locator('.lab-run-head h3')
    expect(head).to_contain_text('진행 중', timeout=30000)
    new_hash = head.inner_text().split('·')[0].replace('실행', '').strip()
    expect(page.get_by_label('평가 진행률')).to_be_visible(timeout=30000)
    expect(head).to_contain_text('완료 · 25/25', timeout=300000)
    expect(head).to_contain_text(new_hash)
    page.wait_for_timeout(1500)
    expect(head).to_contain_text('완료 · 25/25')   # 늦은 응답이 다른 실행으로 바꾸지 않았다
    board = page.get_by_role('region', name='점수판')
    expect(board).to_contain_text('25문항', timeout=300000)
    expect(board).to_contain_text('결과 성공률')
    expect(board).to_contain_text('판정자 정확도')
    cases = page.get_by_role('table', name='사례별 결과 표')
    expect(cases.locator('tbody tr')).to_have_count(25)
    cases.locator('tbody tr').first.click()
    expect(page.get_by_label('턴별 트레이스').first).to_be_visible()
    expect(page.get_by_role('region', name='사분면')).to_be_visible()
    page.screenshot(path=str(work / 'lab-agent-eval.png'), full_page=True)
    assert not errors, errors
    browser.close()
print('lab browser smoke ok')

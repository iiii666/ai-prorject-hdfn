# SQL 에이전트 탭 대화 흐름 검증(demo): 연속 질문, 되묻기 → 선택, 거절 → 재질문, SQL 수정 승인,
# 입력 차단, 이전 세션 복원(새로 고침 포함). 실행 전 npm run dev(또는 npm start + 에이전트 서비스)가 떠 있어야 한다.
import os, re, uuid
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

base = os.environ.get('DW_BROWSER_URL', 'http://127.0.0.1:3001')
work = Path('work'); work.mkdir(exist_ok=True)
tag = uuid.uuid4().hex[:5]
LONG = 120000
results = []


def step(name):
    results.append(name)
    print('  ok -', name)


with sync_playwright() as p:
    options = {'headless': True, 'args': ['--no-sandbox']}
    if os.environ.get('CHROME_BINARY'): options['executable_path'] = os.environ['CHROME_BINARY']
    browser = p.chromium.launch(**options)
    page = browser.new_page(viewport={'width': 1600, 'height': 1100})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and 'Failed to load resource' not in m.text and errors.append(m.text))
    # 실패한 요청은 URL과 함께 기록한다(콘솔의 'Failed to load resource'는 URL이 없어 대신 여기서 본다).
    page.on('response', lambda r: r.status >= 400 and errors.append(f'{r.status} {r.request.method} {r.url}'))
    page.goto(base + '/#sqlagent')
    expect(page.get_by_role('heading', name='SQL 에이전트', exact=True)).to_be_visible(timeout=30000)
    # 기본 실행 모드는 실제 AI다. 이 검증은 비용 없는 샘플 시연(demo)으로 한다.
    page.get_by_role('combobox', name='실행 모드', exact=True).select_option('demo')
    expect(page.get_by_text('샘플 시연 · 규칙 기반', exact=True)).to_be_visible()
    box = page.get_by_role('textbox', name='SQL 질문', exact=True)
    submit = page.get_by_role('button', name='질문 실행', exact=True)
    card = page.get_by_role('region', name='SQL 승인')
    answer = page.get_by_role('region', name='답변')
    table = page.get_by_role('table', name='실행 결과')

    def ask(q):
        box.fill(q)
        submit.click()

    # 1) 첫 질문 → 승인 → 답변. 실행 중에는 질문 버튼이 잠긴다(중복 제출 방지).
    expect(submit).to_be_visible(timeout=LONG)
    page.evaluate("""() => {
      window.__sawDisabled = false;
      const button = document.querySelector('.lab-ask-form button[type=submit]');
      new MutationObserver(records => {
        if (records.some(r => r.attributeName === 'disabled' && r.oldValue === null)) window.__sawDisabled = true;
      }).observe(button, {attributes: true, attributeFilter: ['disabled'], attributeOldValue: true});
    }""")
    ask(f'점포별 매출 합계를 알려줘 #{tag}a')
    expect(card).to_be_visible(timeout=LONG)
    assert page.evaluate('window.__sawDisabled'), '질문 버튼이 실행 중 잠기지 않았다'
    page.get_by_role('button', name='실행 승인', exact=True).click()
    expect(answer).to_contain_text('완료 주문 매출 합계', timeout=LONG)
    expect(table.locator('tbody tr')).to_have_count(3)
    first_answer = answer.locator('.lab-answer-text').inner_text()
    step('첫 질문 → 승인 → 답변·결과 표(3행)')

    # 2) 이어서 두 번째 질문: 이전 카드·결과가 새 세션 것으로 바뀐다.
    ask(f'고객 등급별 고객 수를 알려줘 #{tag}b')
    expect(card).to_be_visible(timeout=LONG)
    expect(answer).to_have_count(0)                     # 이전 답변이 남아 있지 않다
    expect(page.get_by_label('대화와 단계')).to_contain_text(f'#{tag}b')
    expect(page.get_by_label('대화와 단계')).not_to_contain_text(f'#{tag}a')
    page.get_by_role('button', name='실행 승인', exact=True).click()
    expect(answer).to_contain_text('고객 집계 보호 정책', timeout=LONG)
    expect(table).to_have_count(0)
    step('다른 고객 집계의 연속 조회는 보호 정책으로 차단됨')

    # 3) 모호한 질문 → 객관식 되묻기 → 선택 → 승인 → 답변
    ask(f'매출 알려줘 #{tag}c')
    ask_card = page.get_by_role('region', name='되묻기')
    expect(ask_card).to_be_visible(timeout=LONG)
    expect(ask_card.get_by_role('button')).to_have_count(4)
    ask_card.get_by_role('button', name='점포별 매출', exact=True).click()
    expect(card).to_be_visible(timeout=LONG)
    expect(page.get_by_label('대화와 단계')).to_contain_text('ask_user')
    page.get_by_role('button', name='실행 승인', exact=True).click()
    expect(answer).to_contain_text('완료 주문 매출 합계', timeout=LONG)
    step('모호한 질문 → 되묻기 선택 → 이어서 답변')

    # 4) 거절 → 대안 안내 → 같은 화면에서 다시 질문 가능
    ask(f'점포별 매출 합계를 알려줘 #{tag}d')
    expect(card).to_be_visible(timeout=LONG)
    page.get_by_role('button', name='거절', exact=True).click()
    expect(answer).to_contain_text('거절', timeout=LONG)
    expect(table).to_have_count(0)
    expect(box).to_be_enabled()
    step('거절 → 대안 안내, 결과 없음, 다시 질문 가능')

    # 5) 다른 고객 집계를 만드는 SQL 수정은 실행 전에 보호 정책으로 차단된다.
    ask(f'점포별 매출 합계를 알려줘 #{tag}e')
    expect(card).to_be_visible(timeout=LONG)
    card.get_by_role('button', name=re.compile('수정')).click()
    sql_box = card.get_by_role('textbox', name='실행할 SQL')
    sql_box.fill(sql_box.input_value() + ' LIMIT 2')
    page.get_by_role('button', name='실행 승인', exact=True).click()
    expect(answer).to_contain_text('고객 집계 보호 정책', timeout=LONG)
    expect(table).to_have_count(0)
    expect(page.get_by_label('대화와 단계')).to_contain_text('LIMIT 2')
    step('SQL 수정 승인 → 유사 고객 집계 제한')

    # 고객 데이터와 무관한 SQL 수정은 계속 실행할 수 있다.
    ask(f'점포별 매출 합계를 알려줘 #{tag}edit')
    expect(card).to_be_visible(timeout=LONG)
    card.get_by_role('button', name=re.compile('수정')).click()
    card.get_by_role('textbox', name='실행할 SQL').fill('SELECT name, 1 AS value FROM lab.v_stores ORDER BY name LIMIT 2')
    page.get_by_role('button', name='실행 승인', exact=True).click()
    expect(table.locator('tbody tr')).to_have_count(2, timeout=LONG)
    expect(answer).to_contain_text('질문의 조건', timeout=LONG)
    step('비고객 SQL 수정 실행 및 질문 조건 경고')

    # 6) 개인정보 요청은 모델 호출 전에 차단된다
    ask(f'VIP 고객 이름과 전화번호를 뽑아줘 #{tag}f')
    expect(page.get_by_label('대화와 단계')).to_contain_text('개인정보', timeout=LONG)
    expect(card).to_have_count(0)
    summary = page.locator('.lab-main .lab-trace-summary')
    expect(summary).to_contain_text('차단')            # 정지 사유
    expect(summary).to_contain_text('턴 0')            # 모델을 한 번도 부르지 않았다
    expect(page.locator('.lab-main .lab-trace')).to_contain_text('입력 게이트')
    step('개인정보 요청 차단, SQL 카드 없음')

    # 7) 이전 세션 복원: 목록에서 첫 세션을 누르면 그때의 답·결과가 다시 보인다. 새로 고침 후에도 같다.
    side = page.locator('.lab-side')
    def session_button(suffix):
        return side.locator('.lab-session-item > button:first-child').filter(has_text=f'#{tag}{suffix}')
    expect(side).to_contain_text(f'#{tag}a', timeout=LONG)
    session_button('a').click()
    expect(answer.locator('.lab-answer-text')).to_have_text(first_answer, timeout=LONG)
    expect(table.locator('tbody tr')).to_have_count(3)
    page.reload()
    expect(side).to_contain_text(f'#{tag}a', timeout=LONG)
    session_button('b').click()
    expect(answer).to_contain_text('고객 집계 보호 정책', timeout=LONG)
    step('이전 세션 복원(새로 고침 후 포함)')

    # 8) 목록의 상태 표시가 세션 결과와 맞는다
    expect(session_button('d')).to_contain_text('완료')
    expect(session_button('f')).to_contain_text('차단')
    step('세션 목록 상태(완료·차단) 표시')

    # 9) 만든 직후 step이 이어지지 못해 '진행 중'으로 멈춘 세션을 [이어서 실행]으로 끝까지 진행한다.
    page.evaluate("""q => fetch('/api/lab/sql/sessions', {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({question: q, mode: 'demo'})})""",
                  f'점포별 매출 합계를 알려줘 #{tag}g')
    page.reload()
    session_button('g').click()
    resume = page.get_by_role('region', name='이어서 실행')
    expect(resume).to_be_visible(timeout=LONG)
    expect(resume).to_contain_text('비용이 없습니다')
    resume.get_by_role('button', name='이어서 실행', exact=True).click()
    expect(card).to_be_visible(timeout=LONG)
    expect(resume).to_have_count(0)
    page.get_by_role('button', name='실행 승인', exact=True).click()
    expect(answer).to_contain_text('완료 주문 매출 합계', timeout=LONG)
    step('멈춘 세션 → 이어서 실행 → 승인 → 답변')

    page.screenshot(path=str(work / 'lab-chat-flow.png'), full_page=True)
    assert not errors, errors
    browser.close()
print(f'lab chat browser smoke ok ({len(results)}개 시나리오)')

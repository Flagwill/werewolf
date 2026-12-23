"""Real browser acceptance test; runs only offline agents, never spends API quota.

python scripts/browser_smoke.py
Set WEREWOLF_BROWSER if Chromium is not on the default path.
"""

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import sync_playwright, expect
from werewolf.arena import read_lineup
from werewolf.provider import ProviderConfig
from werewolf.server import Application, handler_for
from werewolf.storage import ArchiveStore, ROOT, replay


def verify_badges(page, base, game_id):
    # Exercise the real lobby, HTTP creation and archive resume without making a decision.
    page.locator("#new-button").click()
    page.locator("input[name=provider][value=arena]").check()
    expect(page.locator("[name=strategy]")).to_have_value("dramatic")
    expect(page.locator("[name=human_seat]")).to_be_disabled()
    with patch.object(ProviderConfig, "magpie", side_effect=lambda source, model, **opts:
                      ProviderConfig("https://offline.invalid", model, "", **opts)):
        with page.expect_response(lambda r: r.url.endswith("/api/games") and r.request.method == "POST") as created:
            page.locator("#create-button").click()
        arena_id = created.value.json()["id"]
        expect(page.locator(".seat .model-badge")).to_have_count(6)
        expect(page.locator("#room-chips [data-role=source]")).to_contain_text("HIGH")
        page.goto(f"{base}/?archive={arena_id}", wait_until="networkidle")
        page.locator("#continue-button").click()
        expect(page.locator("#replay-bar")).to_be_hidden()
        expect(page.locator(".seat .model-badge")).to_have_count(6)
        expect(page.locator("#step-button")).to_be_enabled()
    # Decorate only the browser's demo replay. It retains its offline source label.
    lineup = read_lineup()

    def with_badges(route):
        response = route.fetch()
        route.fulfill(response=response, json=response.json() | {"lineup": lineup})

    pattern = f"**/api/archives/{game_id}?*"
    page.route(pattern, with_badges)
    page.goto(f"{base}/?archive={game_id}", wait_until="networkidle")
    expect(page.locator(".seat .model-badge")).to_have_count(6)
    expect(page.locator("#room-chips [data-role=source]")).to_contain_text("非大模型")
    for row in lineup:
        expect(page.locator(f'.seat[data-seat="{row["seat"]}"] .model-badge')).to_have_text(row["label"])
    assert page.locator(".seat .model-badge").evaluate_all(
        "(nodes) => new Set(nodes.map(n => getComputedStyle(n).color)).size") == 6
    page.locator("#replay-slider").evaluate('(e)=>{e.value=e.max;e.dispatchEvent(new Event("change",{bubbles:true}));}')
    expect(page.locator(".msg-meta .model-badge").first).to_be_visible()
    expect(page.locator("#situation-panel .model-badge").first).to_be_visible()
    page.locator("[data-persp=god]").click()
    expect(page.locator(".situation-legend .model-badge").first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("[data-tab=votes]").click()
    expect(page.locator(".ballots > span").first.locator(".model-badge")).to_have_count(2)
    expect(page.locator("#table-links .link").first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert page.locator(".seat .model-badge").evaluate_all(
        "(nodes) => nodes.every(n => n.scrollWidth <= n.clientWidth + 1)")
    page.unroute(pattern, with_badges)
    for file in (ROOT / "examples").glob("*.json"):
        old = json.loads(file.read_text())
        page.goto(f'{base}/?archive={old["id"]}', wait_until="networkidle")
        expect(page.locator("#replay-progress")).to_have_text(f'0 / {old["decisions"]}')
        if old["provider"] == "arena":
            expect(page.locator(".seat .model-badge")).to_have_count(6)
        else:
            expect(page.locator(".model-badge")).to_have_count(0)
        page.locator("#replay-slider").evaluate('(e)=>{e.value=e.max;e.dispatchEvent(new Event("change",{bubbles:true}));}')
        expect(page.locator("#view-switch")).to_be_visible()
        if old["provider"] == "arena":
            expect(page.locator("#replay-progress")).to_have_text(f'{old["decisions"]} / {old["decisions"]}')
            page.locator("[data-tab=votes]").click()
            expect(page.locator(".ballots > span").first.locator(".model-badge")).to_have_count(2)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")


@patch("werewolf.provider.ChatProvider.complete", side_effect=AssertionError("No model calls in browser smoke"))
def main(no_model):
    artifacts = ROOT / "artifacts"
    artifacts.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(Application(ArchiveStore(Path(directory), ROOT / "examples"))))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                executable = os.environ.get("WEREWOLF_BROWSER", "/opt/google/chrome/chrome")
                browser = p.chromium.launch(headless=True, executable_path=executable if Path(executable).exists() else None)
                context = browser.new_context(viewport={"width":1440,"height":1100}, device_scale_factor=1)
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
                page.goto(f'http://127.0.0.1:{server.server_port}', wait_until="networkidle")
                expect(page.locator('#lobby')).to_be_visible()
                expect(page.locator('#room')).to_be_hidden()
                expect(page.locator('#recent-list .archive-item').first).to_be_visible()
                page.screenshot(path=str(artifacts/"01-lobby.png"), full_page=True, animations="disabled")
                page.locator('#rules-nav').click()
                expect(page.locator('#rules-dialog')).to_be_visible()
                page.keyboard.press('Escape')
                page.locator('input[name=provider][value=demo]').check()
                page.locator('input[name=ruleset][value=classic]').check()
                page.locator('[name=rounds]').select_option('1')
                with page.expect_response(lambda response: response.url.endswith('/api/games') and response.request.method == 'POST') as created:
                    page.locator('#create-button').click()
                game_id = created.value.json()['id']
                expect(page.locator('#room')).to_be_visible()
                expect(page.locator('.seat')).to_have_count(6)
                expect(page.locator('#room-chips [data-role=source]')).to_contain_text('非大模型')
                page.locator('#step-button').click()
                expect(page.locator('#decision-count')).to_have_text('1 次决策', timeout=10000)
                expect(page.locator('#step-button')).to_be_enabled(timeout=10000)
                expect(page.locator('.seat-role-badge.wolf')).to_have_count(0)
                page.locator('[data-persp=god]').click()
                expect(page.locator('.seat-role-badge.wolf')).to_have_count(2)
                page.locator('[data-persp=public]').click()
                expect(page.locator('.seat-role-badge.wolf')).to_have_count(0)
                page.locator('#run-button').click()
                expect(page.locator('#run-button')).to_contain_text('暂停自动')
                page.locator('#run-button').click()
                expect(page.locator('#run-button')).to_contain_text('自动对局', timeout=10000)
                expect(page.locator('#run-button')).to_be_enabled(timeout=10000)
                page.locator('#run-button').click()
                expect(page.locator('#game-status')).to_have_text('对局结束', timeout=45000)
                expect(page.locator('#control-title')).to_have_text('好人阵营获胜')
                expect(page.locator('#view-switch')).to_be_visible()
                page.locator('[data-tab="votes"]').click()
                expect(page.locator('.vote-card')).to_have_count(2)
                assert page.locator('#feed progress').first.evaluate('(e)=>e.value') > 0
                assert page.locator('#table-links .link').count() > 0, 'vote arrows are drawn on the table'
                page.locator('[data-persp=god]').click()
                page.locator('[data-tab="audits"]').click()
                expect(page.locator('.audit-card')).to_have_count(21)
                expect(page.locator('#situation-persp')).to_contain_text('全知视角')
                expect(page.locator('#situation-actor option')).to_have_count(6)
                expect(page.locator('.situation-chart')).to_be_visible()
                assert page.locator('.situation-chart .trend-line').count() > 0, 'god view shows suspicion lines'
                with page.expect_download() as downloaded:
                    page.locator('#export-button').click()
                full = json.loads(Path(downloaded.value.path()).read_text())
                assert full['snapshot']['winner'] == 'good'
                assert len(full['snapshot']['audits']) == 21
                page.locator('#archive-nav').click()
                expect(page.locator('#archive-dialog')).to_be_visible()
                page.locator('#archive-filters [data-filter=done]').click()
                page.locator(f'#archive-list [data-archive="{game_id}"]').click()
                expect(page.locator('#replay-bar')).to_be_visible()
                expect(page.locator('#replay-progress')).to_have_text('0 / 21')
                page.locator('[data-persp=public]').click()
                expect(page.locator('.seat-role-badge.wolf')).to_have_count(0)
                expect(page.locator('#situation-persp')).to_contain_text('公开视角')
                expect(page.locator('.situation-lock')).to_contain_text('公开视角不显示怀疑度')
                assert page.locator('.situation-chart').count() == 0, 'public view must not render suspicion chart'
                expect(page.locator('#situation-actor')).to_have_count(0)
                page.locator('#replay-next').click()
                expect(page.locator('#replay-progress')).to_have_text('1 / 21')
                page.keyboard.press('ArrowLeft')
                expect(page.locator('#replay-progress')).to_have_text('0 / 21')
                page.locator('#replay-slider').evaluate('(e)=>{e.value=13;e.dispatchEvent(new Event("change",{bubbles:true}));}')
                expect(page.locator('#replay-progress')).to_have_text('13 / 21')
                page.locator('#perspective').select_option('3')
                expect(page.locator('.seat[data-seat="3"][aria-pressed=true]')).to_have_count(1)
                expect(page.locator('#situation-persp')).to_contain_text('3号玩家视角')
                expect(page.locator('.situation-chart')).to_have_attribute('data-actor', '3')
                assert page.locator('.situation-chart .trend-line').count() > 0, 'player view shows only own suspicion lines'
                expect(page.locator('.situation-lock')).to_have_count(0)
                page.locator('[data-persp=god]').click()
                page.locator('[data-tab="events"]').click()
                expect(page.locator('#situation-persp')).to_contain_text('全知视角')
                expect(page.locator('#situation-actor option')).to_have_count(6)
                page.locator('#situation-actor').select_option('3')
                expect(page.locator('.situation-chart')).to_have_attribute('data-actor', '3')
                page.locator('#toast').wait_for(state='hidden', timeout=6000)
                page.screenshot(path=str(artifacts/"02-game-desktop.png"), full_page=True, animations="disabled")
                page.locator('.situation-event').first.click()
                expect(page.locator('#feed .hl')).to_have_count(1)
                page.locator('[data-persp=public]').click()
                expect(page.locator('#situation-persp')).to_contain_text('公开视角')
                expect(page.locator('.situation-lock')).to_contain_text('公开视角不显示怀疑度')
                with page.expect_download() as downloaded:
                    page.locator('#export-button').click()
                public = json.loads(Path(downloaded.value.path()).read_text())
                assert 'snapshot' not in public and not public['audits']
                assert all('role' not in player for player in public['players'])
                page.set_viewport_size({"width":390,"height":844})
                page.locator('#toast').wait_for(state='hidden', timeout=6000)
                page.screenshot(path=str(artifacts/"03-game-mobile.png"), full_page=True, animations="disabled")
                assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'), 'Mobile horizontal overflow'
                page.locator('#new-button').click()
                expect(page.locator('#lobby')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'), 'Mobile lobby overflow'
                page.screenshot(path=str(artifacts/"04-lobby-mobile.png"), full_page=True, animations="disabled")
                # v2 defaults, refresh persistence and archive continuation.
                page.set_viewport_size({"width":1440,"height":1100})
                page.locator('input[name=provider][value=demo]').check()
                page.locator('input[name=ruleset][value=immersive]').check()
                page.locator('[name=rounds]').select_option('2')
                with page.expect_response(lambda response: response.url.endswith('/api/games') and response.request.method == 'POST') as created:
                    page.locator('#create-button').click()
                immersive_id = created.value.json()['id']
                page.locator('#step-button').click()
                expect(page.locator('#decision-count')).to_have_text('1 次决策', timeout=10000)
                expect(page.locator('#step-button')).to_be_enabled(timeout=10000)
                page.reload(wait_until='networkidle')
                expect(page.locator('#decision-count')).to_have_text('1 次决策')
                page.locator('#archive-nav').click()
                page.locator(f'#archive-list [data-archive="{immersive_id}"]').click()
                expect(page.locator('#replay-progress')).to_have_text('0 / 1')
                page.locator('#continue-button').click()
                expect(page.locator('#decision-count')).to_have_text('1 次决策')
                expect(page.locator('#replay-bar')).to_be_hidden()
                page.locator('#run-button').click()
                expect(page.locator('#game-status')).to_have_text('对局结束', timeout=45000)
                assert page.locator('.ask').count() > 0
                page.locator('#review-button').click()
                expect(page.locator('#review-view')).to_be_visible()
                expect(page.locator('.identity')).to_have_count(6)
                # Agent-review UI is tested with the explicit offline baseline;
                # this test never sends any archive to an external model.
                expect(page.locator('#ai-review-panel')).to_be_visible()
                page.locator('#review-provider').select_option('demo')
                page.locator('#ai-review-start').click()
                expect(page.locator('#ai-review-start')).to_have_text('复盘已保存', timeout=10000)
                expect(page.locator('.reflection')).to_have_count(6)
                expect(page.locator('.coach')).to_have_count(1)
                expect(page.locator('#ai-review-source')).to_contain_text('非模型')
                with page.expect_download() as downloaded:
                    page.locator('#ai-review-export').click()
                review = json.loads(Path(downloaded.value.path()).read_text())
                assert review['completed_steps'] == 7 and review['stats']['requests'] == 0
                assert review['provider'] == 'demo'
                page.reload(wait_until='networkidle')
                page.locator('#view-switch [data-view=review]').click()
                expect(page.locator('#ai-review-start')).to_have_text('复盘已保存', timeout=10000)
                expect(page.locator('.reflection')).to_have_count(6)
                page.locator('#ai-review-panel').screenshot(path=str(artifacts/'11-agent-review-desktop.png'), animations='disabled')
                page.locator('#review-view').screenshot(path=str(artifacts/'12-review-view.png'), animations='disabled')
                page.locator('[data-review-event]').first.click()
                expect(page.locator('#table-view')).to_be_visible()
                expect(page.locator('#feed .hl')).to_have_count(1)
                page.locator('#toast').wait_for(state='hidden', timeout=6000)
                page.screenshot(path=str(artifacts/'06-immersive-desktop.png'), full_page=True, animations='disabled')
                page.set_viewport_size({"width":390,"height":844})
                page.screenshot(path=str(artifacts/'07-immersive-mobile.png'), full_page=True, animations='disabled')
                assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
                page.locator('#view-switch [data-view=review]').click()
                page.screenshot(path=str(artifacts/'13-review-mobile.png'), full_page=True, animations='disabled')
                assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'), 'Review mobile overflow'
                # Theme toggle persists.
                page.set_viewport_size({"width":1440,"height":1100})
                before = page.evaluate('document.documentElement.dataset.theme')
                page.locator('#theme-toggle').click()
                after = page.evaluate('document.documentElement.dataset.theme')
                assert before != after
                page.screenshot(path=str(artifacts/'05-theme-alt.png'), animations='disabled')
                page.reload(wait_until='networkidle')
                assert page.evaluate('document.documentElement.dataset.theme') == after
                page.locator('#theme-toggle').click()
                # New experiment uses explicit demo only: train 6, evaluate 6+6.
                page.locator('.appbar a[href="/lab"]').click()
                expect(page).to_have_url(f'http://127.0.0.1:{server.server_port}/lab')
                page.locator('#lab-provider').select_option('demo')
                with page.expect_response(lambda response: response.url.endswith('/api/experiments') and response.request.method == 'POST') as created:
                    page.locator('#create-experiment').click()
                experiment_id = created.value.json()['id']
                expect(page.locator('#lab-status')).to_have_text('已完成', timeout=30000)
                expect(page.locator('#lab-source')).to_have_text('离线验证 · 非模型')
                expect(page.locator('#player-results tr')).to_have_count(6)
                expect(page.locator('.method-card')).to_have_count(3)
                expect(page.locator('.memory-card')).to_have_count(6)
                expect(page.locator('.game-card')).to_have_count(18)
                page.locator('.memory-card summary').first.click()
                expect(page.locator('.memory-card details').first).to_have_attribute('open', '')
                with page.expect_download() as downloaded:
                    page.locator('#download-summary').click()
                experiment = json.loads(Path(downloaded.value.path()).read_text())
                assert experiment['completed'] == {'before': 6, 'train': 6, 'after': 6}
                assert experiment['stats']['requests'] == 0 and len(experiment['pairs']) == 6
                page.screenshot(path=str(artifacts/'15-learning-lab-desktop.png'), full_page=True, animations='disabled')
                page.reload(wait_until='networkidle')
                expect(page.locator('#lab-status')).to_have_text('已完成')
                page.set_viewport_size({"width":390,"height":844})
                page.screenshot(path=str(artifacts/'16-learning-lab-mobile.png'), full_page=True, animations='disabled')
                assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'), 'Lab mobile overflow'
                page.locator('.game-card a').first.click()
                expect(page.locator('#replay-bar')).to_be_visible()
                expect(page.locator('.seat-role-badge.wolf')).to_have_count(0)
                verify_badges(page, f"http://127.0.0.1:{server.server_port}", immersive_id)

                # Human seat flow: offline demo, immersive, perspective lock, reload, UI actions, finish and replay.
                page.set_viewport_size({"width": 1440, "height": 1100})
                page.locator('#new-button').click()
                expect(page.locator('#lobby')).to_be_visible()
                page.locator('input[name=provider][value=demo]').check()
                page.locator('input[name=ruleset][value=immersive]').check()
                page.locator('[name=rounds]').select_option('2')
                page.locator('#seed-input').fill('42')
                page.locator('[name=human_seat]').select_option('4')
                with page.expect_response(lambda response: response.url.endswith('/api/games') and response.request.method == 'POST') as created:
                    page.locator('#create-button').click()
                human_id = created.value.json()['id']
                expect(page.locator('#room')).to_be_visible()
                expect(page.locator('#room-chips')).to_contain_text('真人 4 号入座')
                expect(page.locator('#perspective-bar')).to_be_hidden()
                expect(page.locator('.seat-role-badge')).to_have_count(1)
                expect(page.locator('.seat[data-seat="4"] .seat-role-badge.villager')).to_have_count(1)
                expect(page.locator('[data-persp=god]')).to_be_hidden()
                page.locator('.seat[data-seat="5"]').click()
                expect(page.locator('.seat[data-seat="4"]')).to_have_attribute('aria-pressed', 'true')
                expect(page.locator('.seat[data-seat="5"]')).to_have_attribute('aria-pressed', 'false')
                import urllib.error
                import urllib.request
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/games/{human_id}?perspective=god")
                    raise AssertionError("live human game allowed god perspective")
                except urllib.error.HTTPError as error:
                    assert error.code == 400
                page.locator('#run-button').click()
                expect(page.locator('#human-panel')).to_be_visible(timeout=15000)
                expect(page.locator('#game-status')).to_have_text('轮到你行动')
                expect(page.locator('#step-button')).to_be_disabled()
                expect(page.locator('#run-button')).to_be_disabled()
                expect(page.locator('.human-meta')).to_contain_text('白天讨论')
                assert 'undefined' not in page.locator('.human-panel').inner_text()
                page.reload(wait_until='networkidle')
                expect(page.locator('#human-panel')).to_be_visible()
                expect(page.locator('#perspective-bar')).to_be_hidden()
                expect(page.locator('.seat-role-badge')).to_have_count(1)
                expect(page.locator('.human-meta')).to_contain_text('白天讨论')
                page.locator('#human-panel textarea[name=speech]').fill('我是4号村民，先回应公开质疑并给出我的判断。')
                page.locator('#human-panel select[name=claim]').select_option('villager')
                page.locator('#human-panel select[name=stance]').select_option('2')
                page.locator('#human-panel select[name=question_to]').select_option('2')
                page.locator('#human-panel input[name=question]').fill('你如何解释自己的提名？')
                page.locator('#human-panel input[name=reason]').fill('本人依据公开信息决定')
                human_marker = '记住先观察2号的回应，不盲目跟票。'
                page.locator('#human-panel input[name=memory]').fill(human_marker)
                before_decisions = int(page.locator('#decision-count').inner_text().split()[0])
                with page.expect_response(lambda response: response.url.endswith(f'/api/games/{human_id}/human') and response.request.method == 'POST') as submitted:
                    page.locator('#human-panel button[type=submit]').click()
                assert submitted.value.status == 202
                wait_human = r"""(min) => {
                  const text = document.querySelector('#game-status')?.textContent || '';
                  const count = Number((document.querySelector('#decision-count')?.textContent || '0').match(/\d+/)?.[0] || 0);
                  const panel = document.querySelector('#human-panel');
                  return count >= min && (text === '对局结束' || (text === '轮到你行动' && panel && !panel.hidden));
                }"""
                page.wait_for_function(wait_human, arg=before_decisions + 1, timeout=30000)
                expect(page.locator('.human-memory')).to_contain_text(human_marker)
                expect(page.locator('#toast')).to_be_visible()
                page.screenshot(path=str(artifacts/'08-human-live-desktop.png'), full_page=True, animations='disabled')
                with page.expect_download() as downloaded:
                    page.locator('#export-button').click()
                own_export = json.loads(Path(downloaded.value.path()).read_text())
                assert own_export['human_seat'] == 4 and 'snapshot' not in own_export
                assert all('role' not in p for p in own_export['players'] if p['id'] != 4)
                page.set_viewport_size({"width": 390, "height": 844})
                page.locator('#toast').wait_for(state='hidden', timeout=6000)
                page.screenshot(path=str(artifacts/'09-human-live-mobile.png'), full_page=True, animations='disabled')
                assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'), 'Human panel mobile overflow'
                page.set_viewport_size({"width": 1440, "height": 1100})
                for _ in range(12):
                    if page.locator('#game-status').inner_text() == '对局结束':
                        break
                    expect(page.locator('#human-panel')).to_be_visible(timeout=30000)
                    count_before = int(page.locator('#decision-count').inner_text().split()[0])
                    if page.locator('#human-panel textarea[name=speech]').count():
                        page.locator('#human-panel textarea[name=speech]').fill('我是4号，结合公开信息继续给出本轮判断。')
                    with page.expect_response(lambda response: response.url.endswith(f'/api/games/{human_id}/human') and response.request.method == 'POST') as submitted:
                        page.locator('#human-panel button[type=submit]').click()
                    assert submitted.value.status == 202
                    page.wait_for_function(wait_human, arg=count_before + 1, timeout=30000)
                expect(page.locator('#game-status')).to_have_text('对局结束')
                expect(page.locator('#view-switch')).to_be_visible()
                expect(page.locator('#perspective-bar')).to_be_visible()
                expect(page.locator('#human-panel')).to_be_hidden()
                page.locator('[data-persp=god]').click()
                expect(page.locator('.seat-role-badge')).to_have_count(6)
                with page.expect_download() as downloaded:
                    page.locator('#export-button').click()
                human_god = json.loads(Path(downloaded.value.path()).read_text())
                assert human_god['snapshot']['human_seat'] == 4
                assert any(a.get('source') == 'human' for a in human_god['snapshot']['audits'])
                assert all(a.get('generation') == {'source': 'human'} for a in human_god['snapshot']['audits'] if a.get('source') == 'human')
                assert all('observation' not in a for a in own_export['audits'])
                assert replay(human_god).state == human_god['snapshot']
                page.locator('#archive-nav').click()
                expect(page.locator('#archive-dialog')).to_be_visible()
                expect(page.locator(f'#archive-list .archive-item:has([data-archive="{human_id}"])')).to_contain_text('真人 4 号入座')
                page.locator('#archive-dialog [data-close]').click()
                page.screenshot(path=str(artifacts/'10-human-finished.png'), full_page=True, animations='disabled')
                assert not errors, '\n'.join(errors)

                # Reverse-proxy subpath mode: same UI and API under /werewolf/.
                sub_temp = tempfile.TemporaryDirectory()
                sub_app = Application(ArchiveStore(Path(sub_temp.name), ROOT / "examples"))
                sub_server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(sub_app, base_path="/werewolf"))
                sub_thread = threading.Thread(target=sub_server.serve_forever, daemon=True)
                sub_thread.start()
                try:
                    sub_base = f'http://127.0.0.1:{sub_server.server_port}'
                    sub_context = browser.new_context(viewport={"width":1280,"height":900})
                    sub_page = sub_context.new_page()
                    sub_errors, bad_responses = [], []
                    sub_page.on("pageerror", lambda error: sub_errors.append(str(error)))
                    sub_page.on("console", lambda message: sub_errors.append(message.text) if message.type == "error" else None)
                    sub_page.on("response", lambda response: bad_responses.append((response.status, response.url)) if response.status >= 400 else None)
                    sub_page.goto(f'{sub_base}/werewolf/', wait_until="networkidle")
                    expect(sub_page.locator('#lobby')).to_be_visible()
                    expect(sub_page.locator('#recent-list .archive-item').first).to_be_visible()
                    expect(sub_page.locator('.appbar a[href="/werewolf/lab"]')).to_be_visible()
                    sub_page.locator('.appbar a[href="/werewolf/lab"]').click()
                    expect(sub_page).to_have_url(f'{sub_base}/werewolf/lab')
                    sub_page.wait_for_load_state('networkidle')
                    expect(sub_page.locator('#lab-empty')).to_be_visible()
                    sub_page.locator('.appbar a.brand').click()
                    expect(sub_page).to_have_url(f'{sub_base}/werewolf/')
                    sub_page.wait_for_load_state('networkidle')
                    sub_page.locator('input[name=provider][value=demo]').check()
                    sub_page.locator('input[name=ruleset][value=classic]').check()
                    sub_page.locator('[name=rounds]').select_option('1')
                    with sub_page.expect_response(lambda response: response.url.endswith('/werewolf/api/games') and response.request.method == 'POST') as created:
                        sub_page.locator('#create-button').click()
                    sub_created = created.value
                    assert sub_created.status == 201
                    expect(sub_page.locator('#room')).to_be_visible()
                    sub_page.locator('#step-button').click()
                    expect(sub_page.locator('#decision-count')).to_have_text('1 次决策', timeout=10000)
                    sub_page.locator('#archive-nav').click()
                    expect(sub_page.locator('#archive-dialog')).to_be_visible()
                    expect(sub_page.locator('#archive-list .archive-item').first).to_be_visible()
                    assert not sub_errors, '\n'.join(sub_errors)
                    assert not bad_responses, f'Unexpected failed responses under /werewolf/: {bad_responses}'
                    sub_context.close()
                finally:
                    sub_server.shutdown()
                    sub_server.server_close()
                    sub_temp.cleanup()
                no_model.assert_not_called()
                browser.close()
                print('PASS: arena badges on offline replay, legacy examples, classic + immersive games, human-seat live flow with lock/reload/actions/replay, agent review, 18-game learning experiment (explicit offline), memories, frozen evaluation, export, archive links, cached reload and 390px layout; /werewolf subpath assets, navigation and API; no browser errors, 404s or external model requests.')
        finally:
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    main()

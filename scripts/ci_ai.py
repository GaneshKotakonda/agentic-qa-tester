"""Optional AI check for a reviewed, default-branch CI checkout."""

import os
import re
import subprocess
from dataclasses import replace
from pathlib import Path


SHA_PATTERN = re.compile(r'[0-9a-f]{40}')


def ai_admission(env, checked_out_sha):
    expected_sha = env.get('GITHUB_SHA', '')
    trusted_ref = env.get('QA_TRUSTED_REF', '')
    if (env.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
            or not trusted_ref.startswith('refs/heads/') or env.get('GITHUB_REF') != trusted_ref
            or not SHA_PATTERN.fullmatch(expected_sha) or checked_out_sha != expected_sha):
        return 'untrusted_checkout'
    if not env.get('GEMINI_API_KEY', '').strip():
        return 'missing_ai_key'
    return None


def record_message(message):
    print(message)
    if summary := os.getenv('GITHUB_STEP_SUMMARY'):
        with Path(summary).open('a', encoding='utf-8') as file:
            file.write(f'\n## Optional Gemini QA\n\n{message}\n')


def execute_check(key):
    from playwright.sync_api import sync_playwright

    from runner.agent.demo import DEMO_POLICY, SUCCESS_STEP
    from runner.agent.loop import run_agent
    from runner.agent.provider import GeminiProvider
    from runner.agent.safety import attach_network_guard, get_origin
    from runner.agent.state import AgentConfig
    from runner.models import TestCase
    from runner.reporting import create_run_dir, save_report
    from scripts.pr_qa import BASE_URL, ROOT, local_demo
    from datetime import datetime, timezone

    _, directory = create_run_dir(ROOT / 'artifacts' / 'ci-ai')
    started = datetime.now(timezone.utc).isoformat()
    policy = replace(DEMO_POLICY, allowed_origins=frozenset({get_origin(BASE_URL)}))
    # Public fixture values are taken from the checked-out deterministic demo spec.
    spec = TestCase.model_validate_json((ROOT / 'specs' / 'login_valid.json').read_bytes())
    fixture = [step.value for step in spec.steps if step.action == 'fill']
    secrets = {'{{GEMINI_API_KEY}}': key, '{{LOGIN_EMAIL}}': fixture[0], '{{LOGIN_PASSWORD}}': fixture[1]}
    goal = 'Sign in using {{LOGIN_EMAIL}} and {{LOGIN_PASSWORD}} exactly as placeholders, then verify Dashboard appears.'
    with local_demo(directory), sync_playwright() as playwright, playwright.chromium.launch() as browser:
        with browser.new_context(service_workers='block', accept_downloads=False) as context:
            attach_network_guard(context, policy)
            page = context.new_page()
            page.goto(f'{BASE_URL}/login', wait_until='domcontentloaded', timeout=10_000)
            result = run_agent(page=page, base_url=BASE_URL, goal=goal, success_step=SUCCESS_STEP,
                               provider=GeminiProvider(api_key=key), policy=policy, secrets=secrets,
                               config=AgentConfig(max_steps=8, max_duration_seconds=75))
    save_report(directory, {
        'mode': 'ai', 'run_id': directory.name, 'test_name': 'AI demo login', 'started_at': started,
        'status': result.status, 'duration_seconds': result.elapsed_seconds, 'verification': result.verification,
        'error_code': result.diagnostics.failure_category,
        'steps': [{'step_index': step.index, 'action': step.action, 'duration_ms': step.duration_ms,
                   'status': 'PASS' if step.status == 'OK' else 'FAIL', 'error': step.error_type}
                  for step in result.actions],
    })
    record_message(f'{result.status} · {result.verification} · {result.steps_executed} actions')
    return int(result.status != 'PASS' or result.verification != 'passed')


def main():
    checkout = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=5)
    reason = ai_admission(os.environ, checkout.stdout.strip() if checkout.returncode == 0 else '')
    if reason:
        record_message(f'AI skipped ({reason}).')
        return 0
    key = os.environ.pop('GEMINI_API_KEY')
    os.environ['PYTHON_DOTENV_DISABLED'] = '1'
    try:
        return execute_check(key)
    except Exception as error:
        record_message(f'AI check could not complete ({type(error).__name__}).')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

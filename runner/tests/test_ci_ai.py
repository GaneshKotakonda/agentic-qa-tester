from scripts.ci_ai import ai_admission


SHA = 'a' * 40
TRUSTED = {'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/main',
           'QA_TRUSTED_REF': 'refs/heads/main', 'GITHUB_SHA': SHA}


def test_missing_key_skips_ai():
    assert ai_admission(TRUSTED, SHA) == 'missing_ai_key'


def test_fork_pr_remains_on_secret_free_baseline():
    assert ai_admission({**TRUSTED, 'GITHUB_EVENT_NAME': 'pull_request'}, SHA) == 'untrusted_checkout'


def test_untrusted_branch_or_checkout_cannot_use_a_key():
    env = {**TRUSTED, 'GEMINI_API_KEY': 'test-only-key'}
    assert ai_admission({**env, 'GITHUB_REF': 'refs/heads/contributor'}, SHA) == 'untrusted_checkout'
    assert ai_admission(env, 'b' * 40) == 'untrusted_checkout'
    assert ai_admission(env, SHA) is None


def test_pr_workflow_never_injects_secret_or_uses_trusted_environment():
    from pathlib import Path
    workflows = Path(__file__).resolve().parents[2] / '.github' / 'workflows'
    pr = (workflows / 'agentic-qa.yml').read_text()
    trusted = (workflows / 'agentic-qa-trusted.yml').read_text()
    assert 'pull_request:' in pr and 'pull_request_target' not in pr
    assert 'secrets.' not in pr and 'environment:' not in pr
    assert 'workflow_dispatch' in trusted and 'github.ref_protected' in trusted
    assert 'environment: qa-trusted' in trusted

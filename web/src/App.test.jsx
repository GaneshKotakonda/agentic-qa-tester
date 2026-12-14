import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { expect, test, vi } from 'vitest';
import { App } from './App.jsx';

const created = '2026-12-01T09:00:00Z';
const success = { action: 'assert_visible', target: { by: 'test_id', value: 'dashboard-title' } };
const login = { id: 'case-login', name: 'Dashboard login', base_url: 'http://localhost:5173/', mode: 'ai', created_at: created, success_step: success };
const settings = { ...login, id: 'case-settings', name: 'Settings smoke test', mode: 'structured' };
const passedRun = { id: 'run-pass', test_case_id: login.id, status: 'passed', created_at: created };
const failedRun = { id: 'run-fail', test_case_id: login.id, status: 'failed', created_at: created };

function respond(body, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function apiFixture({ cases = [], runs = [], createError = null, detail = null } = {}) {
  const savedCases = [...cases];
  const fetch = vi.fn(async (url, options) => {
    const { pathname } = new URL(url);
    if (pathname === '/health') return respond({ status: 'ok' });
    if (pathname === '/api/runs') return respond(runs);
    if (pathname === `/api/runs/${detail?.id}`) return respond(detail);
    if (pathname === '/api/test-cases') {
      if (options.method !== 'POST') return respond(savedCases);
      if (createError) return respond(createError, 422);
      const saved = { ...JSON.parse(options.body), id: 'new-case', created_at: created };
      savedCases.unshift(saved);
      return respond(saved, 201);
    }
    throw new Error(`Unexpected request to ${pathname}`);
  });
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

function open(route) {
  return render(<MemoryRouter initialEntries={[route]}><App /></MemoryRouter>);
}

async function fillBasics(user, name) {
  await user.type(screen.getByLabelText('Test name'), name);
  await user.type(screen.getByLabelText('Website URL'), 'http://localhost:5173');
  await user.type(screen.getByLabelText('Locator value'), 'dashboard-title');
}

function submittedCases(fetch) {
  return fetch.mock.calls.filter(([, options]) => options?.method === 'POST').map(([, { body }]) => JSON.parse(body));
}

test('overview uses API data for metrics, recent runs, and outcomes', async () => {
  apiFixture({ cases: [login, settings], runs: [passedRun, failedRun, { ...failedRun, id: 'run-active', status: 'running' }] });
  open('/');
  expect(screen.getByRole('heading', { name: 'Overview' })).toBeInTheDocument();
  expect(screen.getByText(/Loading workspace overview/)).toBeInTheDocument();
  const metrics = await screen.findByRole('region', { name: 'Workspace metrics' });
  expect(within(metrics).getByText('1 AI-assisted · 1 structured')).toBeInTheDocument();
  expect(within(metrics).getByText('50%')).toBeInTheDocument();
  expect(within(metrics).getByText('1 queued or running')).toBeInTheDocument();
  const recent = screen.getByRole('table');
  expect(within(recent).getAllByRole('rowheader', { name: /Dashboard login/ })).toHaveLength(3);
  const outcomes = screen.getByRole('list', { name: '2 completed runs' });
  expect(within(outcomes).getByText('Inconclusive')).toBeInTheDocument();
});

test('lists saved cases and combines text and mode filters', async () => {
  apiFixture({ cases: [login, settings] });
  const user = userEvent.setup();
  open('/test-cases');
  expect(await screen.findByText('Dashboard login')).toBeInTheDocument();
  expect(screen.getByText('Settings smoke test')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Filter by execution mode'), 'structured');
  expect(screen.queryByText('Dashboard login')).not.toBeInTheDocument();
  await user.type(screen.getByRole('searchbox', { name: 'Search test cases' }), 'login');
  expect(screen.getByText('No matching cases')).toBeInTheDocument();
});

test('saves an AI case and loads it again from the API after remount', async () => {
  const fetch = apiFixture();
  const user = userEvent.setup();
  const { unmount } = open('/test-cases/new');
  await fillBasics(user, 'AI login verification');
  await user.type(screen.getByLabelText('Plain-English goal'), 'Sign in and verify the dashboard');
  await user.click(screen.getByRole('button', { name: 'Save test case' }));
  expect(await screen.findByText(/was saved/)).toBeInTheDocument();
  expect(submittedCases(fetch)).toEqual([{
    name: 'AI login verification', base_url: 'http://localhost:5173', mode: 'ai',
    goal: 'Sign in and verify the dashboard', success_step: success,
  }]);
  expect(await screen.findByRole('rowheader', { name: /AI login verification/ })).toBeInTheDocument();

  unmount();
  open('/test-cases');
  expect(await screen.findByRole('rowheader', { name: /AI login verification/ })).toBeInTheDocument();
  expect(screen.queryByText(/was saved/)).not.toBeInTheDocument();
});

test('saves structured steps in the order displayed by the editor', async () => {
  const fetch = apiFixture();
  const user = userEvent.setup();
  open('/test-cases/new');
  await fillBasics(user, 'Structured login verification');
  await user.click(screen.getByRole('radio', { name: /Structured/ }));
  await user.type(within(screen.getByRole('group', { name: 'Step 1' })).getByLabelText('Application path'), '/login');
  await user.click(screen.getByRole('button', { name: 'Add step' }));
  await user.type(within(screen.getByRole('group', { name: 'Step 2' })).getByLabelText('Application path'), '/dashboard');
  await user.click(screen.getByRole('button', { name: 'Move step 2 up' }));
  await user.click(screen.getByRole('button', { name: 'Save test case' }));
  expect(await screen.findByText(/was saved/)).toBeInTheDocument();
  expect(submittedCases(fetch)).toEqual([{
    name: 'Structured login verification', base_url: 'http://localhost:5173', mode: 'structured',
    steps: [{ action: 'goto', path: '/dashboard' }, { action: 'goto', path: '/login' }], success_step: success,
  }]);
});

test('rejects incomplete form input without making a POST request', async () => {
  const fetch = apiFixture();
  const user = userEvent.setup();
  open('/test-cases/new');
  await user.click(screen.getByRole('button', { name: 'Save test case' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Check the highlighted fields');
  expect(screen.getByLabelText('Website URL')).toHaveAccessibleDescription(/Enter a valid website URL/);
  expect(screen.getByLabelText('Plain-English goal')).toHaveAttribute('aria-invalid', 'true');
  expect(submittedCases(fetch)).toEqual([]);
});

test('shows server validation on the affected field without echoing submitted input', async () => {
  apiFixture({ createError: { detail: [{ loc: ['body', 'name'], msg: 'Name was rejected', input: 'private payload' }] } });
  const user = userEvent.setup();
  open('/test-cases/new');
  await fillBasics(user, 'Rejected case');
  await user.type(screen.getByLabelText('Plain-English goal'), 'Look for the dashboard');
  await user.click(screen.getByRole('button', { name: 'Save test case' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Name was rejected');
  expect(screen.getByLabelText('Test name')).toHaveAccessibleDescription('Name was rejected');
  expect(screen.queryByText('private payload')).not.toBeInTheDocument();
});

test('filters history and opens persisted run details', async () => {
  apiFixture({ cases: [login], runs: [passedRun, failedRun], detail: {
    ...failedRun, mode: 'ai', verification: 'assertion_failed', error_code: 'assertion_failed', duration_ms: 300,
    steps: [{ step_index: 1, action: 'assert_visible', status: 'failed', duration_ms: 300, error_code: 'assertion_failed' }],
  } });
  const user = userEvent.setup();
  open('/test-runs');
  await screen.findByRole('table');
  await user.selectOptions(screen.getByLabelText('Filter by status'), 'failed');
  expect(within(screen.getByRole('table')).queryByText('Passed')).not.toBeInTheDocument();
  await user.click(screen.getByRole('link', { name: /View run run-fail/ }));
  expect(await screen.findByRole('heading', { name: 'Execution summary' })).toBeInTheDocument();
  expect(screen.getByRole('rowheader', { name: /Assert element is visible/ })).toBeInTheDocument();
  expect(screen.getByRole('cell', { name: '300 ms' })).toBeInTheDocument();
});

test('shows an unavailable API error and can retry to an empty state', async () => {
  const fetch = apiFixture();
  let attempts = 0;
  vi.stubGlobal('fetch', (url, options) => {
    if (url.endsWith('/api/test-cases') && attempts++ === 0) return Promise.reject(new TypeError('Failed to fetch'));
    return fetch(url, options);
  });
  const user = userEvent.setup();
  open('/test-cases');
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not reach the API');
  await user.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('No test cases yet')).toBeInTheDocument();
});

test('distinguishes a GitHub CI import and shows its repository, PR and SHA', async () => {
  const imported = {
    ...passedRun, id: 'ci-run', test_case_id: null, case_name: 'CI demo login', source: 'github_ci',
    ci: { repository: 'team/preview', pr_number: 24, commit_sha: 'a'.repeat(40), github_run_id: '90721', run_attempt: 2 },
    verification: 'passed', steps: [],
  };
  apiFixture({ cases: [login], runs: [passedRun, imported], detail: imported });
  const user = userEvent.setup();
  open('/test-runs');
  expect(await screen.findByText('GitHub CI · team/preview #24')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Filter by source'), 'github_ci');
  expect(screen.queryByText('Dashboard login')).not.toBeInTheDocument();
  await user.click(screen.getByRole('link', { name: /View run ci-run/ }));
  expect(await screen.findByText('Imported from GitHub CI')).toBeInTheDocument();
  expect(screen.getByText('a'.repeat(40))).toBeInTheDocument();
  expect(screen.getByRole('link', { name: '#24' })).toHaveAttribute('href', 'https://github.com/team/preview/pull/24');
  expect(screen.getByRole('link', { name: '90721 · attempt 2' })).toHaveAttribute('href', 'https://github.com/team/preview/actions/runs/90721');
});

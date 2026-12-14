import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, test, vi } from 'vitest';
import { App } from './App.jsx';

const created_at = '2026-12-01T09:00:00Z';
const testCase = {
  id: 'case-1', name: 'Login smoke test', mode: 'structured', base_url: 'http://localhost:5173', created_at,
  success_step: { action: 'assert_visible', target: { by: 'test_id', value: 'dashboard-title' } },
};
const queued = { id: 'run-complete-id', test_case_id: testCase.id, status: 'queued', created_at };
const running = { ...queued, status: 'running' };
const failed = {
  ...queued, status: 'failed', verification: 'assertion_failed', error_code: 'assertion_failed',
  artifacts: ['result.json', 'failure.png', 'trace.zip'],
  steps: [{ step_index: 1, action: 'assert_visible', status: 'failed', duration_ms: 5000, error_code: 'assertion_failed' }],
};
const reply = (body, status = 200) => new Response(JSON.stringify(body), { status });

function api({ start = async () => reply(queued, 202), detail = async () => reply(failed) } = {}) {
  const fetch = vi.fn((url, options) => {
    const { pathname } = new URL(url);
    if (pathname === '/health') return Promise.resolve(reply({ status: 'ok' }));
    if (pathname === '/api/test-cases') return Promise.resolve(reply([testCase]));
    if (pathname === '/api/runs' && options.method === 'POST') return start();
    if (pathname === `/api/runs/${queued.id}`) return detail(options.signal);
    throw new Error(`Unexpected request ${pathname}`);
  });
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

function open(path) {
  return render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
}

function postRequests(fetch) {
  return fetch.mock.calls.filter(([, options]) => options.method === 'POST');
}

afterEach(() => vi.useRealTimers());

test('submits one run, shows the full ID, polls to failure and links the evidence', async () => {
  let accept;
  const detail = vi.fn().mockResolvedValueOnce(reply(running)).mockResolvedValueOnce(reply(failed));
  const fetch = api({ start: () => new Promise((resolve) => { accept = resolve; }), detail });
  open('/test-cases');
  const button = await screen.findByRole('button', { name: /Run test Login smoke test/ });
  vi.useFakeTimers();
  fireEvent.click(button);
  fireEvent.click(button);
  expect(button).toBeDisabled();
  expect(postRequests(fetch)).toHaveLength(1);
  expect(JSON.parse(postRequests(fetch)[0][1].body)).toEqual({ test_case_id: testCase.id });

  await act(async () => accept(reply(queued, 202)));
  expect(screen.getByText(queued.id, { exact: true })).toBeInTheDocument();
  expect(within(screen.getByRole('status', { name: 'Run status' })).getByText('Queued')).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(within(screen.getByRole('status', { name: 'Run status' })).getByText('Running')).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(within(screen.getByRole('status', { name: 'Run status' })).getByText('FAIL')).toBeInTheDocument();
  expect(screen.getByRole('cell', { name: '5.0 s' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Download Playwright trace' })).toHaveAttribute('href', expect.stringContaining('/artifacts/trace.zip'));
  const screenshot = screen.getByRole('img', { name: 'Masked browser screenshot at end of run' });
  fireEvent.error(screenshot);
  expect(screen.getByText(/Screenshot is missing or expired/)).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(detail).toHaveBeenCalledTimes(2);
});

test('aborts a pending status request and stops polling on unmount', async () => {
  const detail = vi.fn(() => new Promise(() => {}));
  api({ detail });
  const { unmount } = open(`/test-runs/${queued.id}`);
  expect(detail).toHaveBeenCalledTimes(1);
  const signal = detail.mock.calls[0][0];
  unmount();
  expect(signal.aborted).toBe(true);
});

test('shows the single-worker rejection and permits another attempt', async () => {
  const fetch = api({ start: async () => reply({ detail: 'The local runner is busy' }, 409) });
  open('/test-cases');
  const button = await screen.findByRole('button', { name: /Run test Login smoke test/ });
  fireEvent.click(button);
  expect(await screen.findByRole('alert')).toHaveTextContent('The local runner is busy');
  expect(button).toBeEnabled();
  expect(postRequests(fetch)).toHaveLength(1);
});

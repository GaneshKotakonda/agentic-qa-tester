const routes = {
  health: '/health',
  cases: '/api/test-cases',
  runs: '/api/runs',
};

const validationMessages = {
  raw_credentials_in_case: 'Use credential placeholders in the test case and remove any real credentials.',
  credential_placeholder_required: 'Fill actions require a login credential placeholder.',
  base_origin_not_approved: 'The local runner can only test http://localhost:5173.',
  'The local runner is busy': 'The local runner is busy. Wait for the current run to finish and try again.',
};

export class ApiError extends Error {
  constructor(message, { status, issues = [] } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.issues = issues;
  }
}

const sameOrigin = import.meta.env.VITE_SAME_ORIGIN === 'true';

function apiUrl(path) {
  if (sameOrigin) return path;
  const origin = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/+$/, '');
  return `${origin}${path}`;
}

async function request(path, { method = 'GET', payload, signal } = {}) {
  const headers = { Accept: 'application/json' };
  if (payload !== undefined) headers['Content-Type'] = 'application/json';

  let response;
  try {
    response = await fetch(apiUrl(path), {
      method, headers, credentials: sameOrigin ? 'same-origin' : 'omit', signal,
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError('Could not reach the API. Check that FastAPI and PostgreSQL are running, then try again.');
  }

  const data = await response.json().catch((error) => {
    if (error.name === 'AbortError') throw error;
    return undefined;
  });
  if (response.ok && data !== undefined) return data;
  if (response.ok) throw new ApiError('The API returned an unexpected response.');

  const detail = data?.detail;
  if (Array.isArray(detail)) {
    const issues = detail.map(({ loc, msg }) => ({
      field: (loc ?? []).filter((part) => part !== 'body').join('.'),
      message: (msg || 'Invalid value').replace(/^Value error, /, ''),
    }));
    throw new ApiError('Check the highlighted fields and try again.', { status: response.status, issues });
  }
  const message = typeof detail === 'string'
    ? validationMessages[detail] ?? detail
    : `API request failed (${response.status}). Try again.`;
  throw new ApiError(message, { status: response.status });
}

export const getHealth = (signal) => request(routes.health, { signal });
export const listTestCases = (signal) => request(routes.cases, { signal });
export const createTestCase = (payload, signal) => request(routes.cases, { method: 'POST', payload, signal });
export const startRun = (testCaseId, signal) => request(routes.runs, {
  method: 'POST', payload: { test_case_id: testCaseId }, signal,
});
export const listRuns = (signal) => request(routes.runs, { signal });
export const getRun = (id, signal) => request(`${routes.runs}/${encodeURIComponent(id)}`, { signal });
export const runArtifactUrl = (id, filename) =>
  apiUrl(`${routes.runs}/${encodeURIComponent(id)}/artifacts/${encodeURIComponent(filename)}`);

export async function getOverview(signal) {
  const [cases, runs] = await Promise.all([listTestCases(signal), listRuns(signal)]);
  return { cases, runs };
}

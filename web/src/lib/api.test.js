import { expect, test, vi } from 'vitest';
import { createTestCase, getRun, listTestCases } from './api.js';

function respond(body, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

test('uses the configured API origin and requests persisted cases', async () => {
  vi.stubEnv('VITE_API_URL', 'http://127.0.0.1:8001/');
  const cases = [{ id: 'case-1', name: 'Login' }];
  const fetch = vi.fn().mockResolvedValue(respond(cases));
  vi.stubGlobal('fetch', fetch);
  const { signal } = new AbortController();

  await expect(listTestCases(signal)).resolves.toEqual(cases);
  expect(fetch).toHaveBeenCalledWith('http://127.0.0.1:8001/api/test-cases', expect.objectContaining({
    signal, credentials: 'omit', method: 'GET',
  }));
});

test('posts JSON and maps validation errors to their fields without copying submitted values', async () => {
  const fetch = vi.fn().mockResolvedValue(respond({ detail: [
    { loc: ['body', 'steps', 0, 'path'], msg: 'Use a relative path', input: 'private input' },
  ] }, 422));
  vi.stubGlobal('fetch', fetch);
  const payload = { name: 'Case', mode: 'structured' };

  await expect(createTestCase(payload)).rejects.toMatchObject({
    status: 422, issues: [{ field: 'steps.0.path', message: 'Use a relative path' }],
  });
  expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/api\/test-cases$/), expect.objectContaining({
    method: 'POST', body: JSON.stringify(payload),
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
  }));
});

test('provides a clear unavailable-backend error and leaves aborts intact', async () => {
  const abort = new DOMException('Request cancelled', 'AbortError');
  vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockRejectedValueOnce(abort));
  await expect(listTestCases()).rejects.toThrow('Could not reach the API');
  await expect(listTestCases()).rejects.toBe(abort);
});

test('encodes record IDs and surfaces API not-found details', async () => {
  const fetch = vi.fn().mockResolvedValue(respond({ detail: 'Run not found' }, 404));
  vi.stubGlobal('fetch', fetch);
  await expect(getRun('run/id')).rejects.toMatchObject({ status: 404, message: 'Run not found' });
  expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/api\/runs\/run%2Fid$/), expect.anything());
});

test('reports a useful error when an upstream server returns HTML', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>Gateway error</html>', { status: 502 })));
  await expect(listTestCases()).rejects.toThrow('API request failed (502)');
});

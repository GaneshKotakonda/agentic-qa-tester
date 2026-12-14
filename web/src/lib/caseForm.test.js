import { expect, test } from 'vitest';
import { casePayload, newCase, newStep, validateCase } from './caseForm.js';

const baseCase = { ...newCase(), name: ' Login ', base_url: 'http://localhost:5173', goal: ' Check sign in ' };

test('serializes only fields accepted by FastAPI for each action and mode', () => {
  const form = {
    ...baseCase,
    mode: 'structured',
    steps: [
      { ...newStep('goto'), path: '/login', value: 'unused' },
      { ...newStep('fill'), target: { by: 'label', value: 'Email', name: 'unused' }, value: '{{LOGIN_EMAIL}}' },
      { ...newStep('click'), target: { by: 'role', value: 'button', name: 'Login' } },
    ],
    success_step: { ...newStep('assert_text'), target: { by: 'test_id', value: 'title' }, expected: 'Dashboard', match: 'contains' },
  };
  expect(validateCase(form)).toEqual({});
  expect(casePayload(form)).toEqual({
    name: 'Login', base_url: 'http://localhost:5173', mode: 'structured',
    steps: [
      { action: 'goto', path: '/login' },
      { action: 'fill', target: { by: 'label', value: 'Email' }, value: '{{LOGIN_EMAIL}}' },
      { action: 'click', target: { by: 'role', value: 'button', name: 'Login' } },
    ],
    success_step: { action: 'assert_text', target: { by: 'test_id', value: 'title' }, assertion: { expected: 'Dashboard', mode: 'contains' } },
  });
  expect(casePayload({ ...form, mode: 'ai' })).toEqual({
    name: 'Login', base_url: 'http://localhost:5173', mode: 'ai', goal: 'Check sign in',
    success_step: { action: 'assert_text', target: { by: 'test_id', value: 'title' }, assertion: { expected: 'Dashboard', mode: 'contains' } },
  });
});

test('rejects credentials and query strings in URLs, invalid paths, and unsupported fill values', () => {
  const form = {
    ...baseCase, mode: 'structured', base_url: 'https://user:pass@localhost/?token=secret',
    steps: [{ ...newStep('fill'), value: 'password' }],
    success_step: { ...newStep('wait_for_url'), path: '//example.test/dashboard' },
  };
  expect(validateCase(form)).toMatchObject({
    base_url: expect.stringMatching(/credentials/),
    'steps.0.target.value': expect.any(String), 'steps.0.value': expect.stringMatching(/placeholder/),
    'success_step.path': expect.any(String),
  });
  expect(validateCase({ ...baseCase, base_url: 'https://localhost/?query=true' }).base_url).toMatch(/query/);
});

test('keeps the accessible name optional for role assertions', () => {
  const form = {
    ...baseCase,
    success_step: { ...newStep('assert_visible'), target: { by: 'role', value: 'heading', name: '' } },
  };
  expect(validateCase(form)).toEqual({});
  expect(casePayload(form).success_step).toEqual({
    action: 'assert_visible', target: { by: 'role', value: 'heading' },
  });
});

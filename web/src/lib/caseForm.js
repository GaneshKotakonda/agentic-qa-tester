export const actions = {
  goto: 'Navigate to path',
  fill: 'Fill input',
  click: 'Click element',
  assert_visible: 'Assert element is visible',
  assert_text: 'Assert element text',
  wait_for_url: 'Assert URL path',
};
export const verificationActions = ['assert_visible', 'assert_text', 'wait_for_url'];
export const locatorTypes = { test_id: 'Test ID', role: 'Accessible role', label: 'Label', text: 'Visible text' };
export const fillPlaceholders = ['{{LOGIN_EMAIL}}', '{{LOGIN_PASSWORD}}'];
export const maxSteps = 30;
let nextStepId = 0;

export function usesPath(action) {
  return action === 'goto' || action === 'wait_for_url';
}

export function requiresRoleName(action) {
  return action === 'click' || action === 'fill';
}

export function newStep(action = 'goto') {
  return {
    id: ++nextStepId, action, path: '', target: { by: 'test_id', value: '', name: '' },
    value: '', expected: '', match: 'exact',
  };
}

export function newCase() {
  return {
    name: '', base_url: '', mode: 'ai', goal: '',
    steps: [newStep()], success_step: newStep('assert_visible'),
  };
}

function validateStep(step, prefix, errors) {
  if (usesPath(step.action)) {
    const path = step.path.trim();
    if (!path.startsWith('/') || path.startsWith('//') || /[\\\r\n\t]/.test(path)) {
      errors[`${prefix}.path`] = 'Enter an application path such as /login.';
    }
    return;
  }
  if (!step.target.value.trim()) errors[`${prefix}.target.value`] = 'Enter a locator value.';
  if (step.target.by === 'role' && requiresRoleName(step.action) && !step.target.name.trim()) {
    errors[`${prefix}.target.name`] = 'Enter the accessible name for this role.';
  }
  if (step.action === 'fill' && !fillPlaceholders.includes(step.value)) {
    errors[`${prefix}.value`] = 'Choose a credential placeholder.';
  }
  if (step.action === 'assert_text' && !step.expected.trim()) {
    errors[`${prefix}.assertion.expected`] = 'Enter the expected text.';
  }
}

export function validateCase(form) {
  const errors = {};
  const name = form.name.trim();
  if (!name || name.length > 120) errors.name = 'Enter a test name between 1 and 120 characters.';
  try {
    const url = new URL(form.base_url.trim());
    if (!['http:', 'https:'].includes(url.protocol) || !url.hostname || !/^https?:\/\//i.test(form.base_url.trim())) {
      errors.base_url = 'Enter a website URL beginning with http:// or https://.';
    } else if (url.username || url.password) {
      errors.base_url = 'Remove credentials from the website URL.';
    } else if (url.search || url.hash) {
      errors.base_url = 'Remove the query string and fragment from the website URL.';
    }
  } catch {
    errors.base_url = 'Enter a valid website URL such as http://localhost:5173.';
  }

  if (form.mode === 'ai') {
    const goal = form.goal.trim();
    if (!goal || goal.length > 2000) errors.goal = 'Enter a test goal between 1 and 2,000 characters.';
  } else {
    if (form.steps.length < 1 || form.steps.length > maxSteps) {
      errors.steps = `Add between 1 and ${maxSteps} steps.`;
    }
    form.steps.forEach((step, index) => validateStep(step, `steps.${index}`, errors));
  }
  validateStep(form.success_step, 'success_step', errors);
  return errors;
}

function stepPayload(step) {
  const { action, target } = step;
  if (usesPath(action)) return { action, path: step.path.trim() };

  const data = { action, target: { by: target.by, value: target.value.trim() } };
  if (target.by === 'role' && target.name.trim()) data.target.name = target.name.trim();
  if (action === 'fill') data.value = step.value;
  if (action === 'assert_text') data.assertion = { expected: step.expected, mode: step.match };
  return data;
}

export function casePayload(form) {
  return {
    name: form.name.trim(), base_url: form.base_url.trim(), mode: form.mode,
    ...(form.mode === 'ai' ? { goal: form.goal.trim() } : { steps: form.steps.map(stepPayload) }),
    success_step: stepPayload(form.success_step),
  };
}

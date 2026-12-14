import { actions, fillPlaceholders, locatorTypes, requiresRoleName, usesPath, verificationActions } from '../lib/caseForm.js';

export function FormField({ as: Element = 'input', label, name, error, hint, children, ...props }) {
  const describedBy = [hint && `${name}-hint`, error && `${name}-error`].filter(Boolean).join(' ');
  return <div className="form-field">
    <label htmlFor={name}>{label}</label>
    <Element {...props} id={name} name={name} aria-invalid={error ? true : undefined} aria-describedby={describedBy || undefined}>
      {children}
    </Element>
    {hint && <p className="field-hint" id={`${name}-hint`}>{hint}</p>}
    {error && <p className="field-error" id={`${name}-error`}>{error}</p>}
  </div>;
}

export function StepEditor({ step, prefix, onChange, errors, verificationOnly = false }) {
  const { action, target } = step;
  const allowedActions = verificationOnly ? verificationActions : Object.keys(actions);
  const field = (key) => ({ name: `${prefix}.${key}`, error: errors[`${prefix}.${key}`] });
  const update = (event) => onChange({ ...step, [event.target.name.slice(prefix.length + 1)]: event.target.value });
  const updateTarget = (event) => {
    const key = event.target.name.split('.').at(-1);
    onChange({ ...step, target: { ...target, [key]: event.target.value } });
  };
  let locatorPlaceholder = 'dashboard-title';
  if (target.by === 'role') locatorPlaceholder = 'button';
  else if (target.by !== 'test_id') locatorPlaceholder = 'Sign in';

  return <div className="step-fields">
    <FormField as="select" label={verificationOnly ? 'Assertion' : 'Action'} {...field('action')} value={action} onChange={update}>
      {allowedActions.map((key) => <option key={key} value={key}>{actions[key]}</option>)}
    </FormField>
    {usesPath(action) ? <FormField label="Application path" {...field('path')} value={step.path} onChange={update} placeholder="/dashboard" aria-required="true" /> : <>
      <FormField as="select" label="Locator type" {...field('target.by')} value={target.by} onChange={updateTarget}>
        {Object.entries(locatorTypes).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </FormField>
      <FormField label="Locator value" {...field('target.value')} value={target.value} onChange={updateTarget} placeholder={locatorPlaceholder} aria-required="true" />
      {target.by === 'role' && <FormField label="Accessible name" {...field('target.name')} value={target.name} onChange={updateTarget}
        placeholder={requiresRoleName(action) ? 'Login' : 'Optional'} aria-required={requiresRoleName(action) || undefined} />}
    </>}
    {action === 'fill' && <FormField as="select" label="Fill value" {...field('value')} value={step.value} onChange={update} aria-required="true">
      <option value="">Choose a placeholder</option>
      {fillPlaceholders.map((placeholder) => <option key={placeholder}>{placeholder}</option>)}
    </FormField>}
    {action === 'assert_text' && <>
      <FormField label="Expected text" {...field('assertion.expected')} value={step.expected} aria-required="true"
        onChange={(event) => onChange({ ...step, expected: event.target.value })} placeholder="Dashboard" />
      <FormField as="select" label="Match type" {...field('assertion.mode')} value={step.match}
        onChange={(event) => onChange({ ...step, match: event.target.value })}>
        <option value="exact">Exact text</option><option value="contains">Contains text</option>
      </FormField>
    </>}
  </div>;
}

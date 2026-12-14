import { AlertCircle, ArrowDown, ArrowLeft, ArrowUp, Check, ListChecks, Plus, Sparkles, Trash2 } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { PageHeading } from '../components/Shared.jsx';
import { FormField, StepEditor } from '../components/StepEditor.jsx';
import { createTestCase } from '../lib/api.js';
import { casePayload, maxSteps, newCase, newStep, validateCase } from '../lib/caseForm.js';

function FormSection({ title, description, children }) {
  return <section className="panel form-section">
    <div className="form-section-heading"><h2>{title}</h2>{description && <p>{description}</p>}</div>
    {children}
  </section>;
}

const modes = [
  { value: 'ai', label: 'AI-assisted', description: 'Describe what to test in plain English.', icon: Sparkles },
  { value: 'structured', label: 'Structured', description: 'Define the exact steps to execute.', icon: ListChecks },
];

function ModeOptions({ mode, onChange }) {
  return <fieldset className="mode-options">
    <legend>Execution mode</legend>
    <div className="mode-grid">{modes.map(({ value, label, description, icon: Icon }) => (
      <label className="mode-option" key={value}>
        <input type="radio" name="mode" value={value} checked={mode === value} onChange={onChange} />
        <span className="mode-option-icon"><Icon size={18} aria-hidden="true" /></span>
        <span className="mode-option-copy"><strong>{label}</strong><span>{description}</span></span>
      </label>
    ))}</div>
  </fieldset>;
}

function StructuredSteps({ steps, errors, setSteps }) {
  function moveStep(index, direction) {
    const reordered = [...steps];
    const other = index + direction;
    [reordered[index], reordered[other]] = [reordered[other], reordered[index]];
    setSteps(reordered);
  }

  return <FormSection title="Structured steps" description="Steps run in the order shown. Use placeholders for login inputs.">
    {errors.steps && <p className="field-error">{errors.steps}</p>}
    <div className="step-list">
      {steps.map((step, index) => <fieldset className="step-card" key={step.id}>
        <legend className="sr-only">Step {index + 1}</legend>
        <div className="step-heading">
          <strong>Step {index + 1}</strong>
          <div className="step-controls">
            <button className="icon-button" type="button" aria-label={`Move step ${index + 1} up`} disabled={index === 0} onClick={() => moveStep(index, -1)}><ArrowUp size={16} aria-hidden="true" /></button>
            <button className="icon-button" type="button" aria-label={`Move step ${index + 1} down`} disabled={index === steps.length - 1} onClick={() => moveStep(index, 1)}><ArrowDown size={16} aria-hidden="true" /></button>
            <button className="icon-button delete-step" type="button" aria-label={`Remove step ${index + 1}`} onClick={() => setSteps(steps.filter(({ id }) => id !== step.id))}><Trash2 size={16} aria-hidden="true" /></button>
          </div>
        </div>
        <StepEditor step={step} prefix={`steps.${index}`} errors={errors}
          onChange={(edited) => setSteps(steps.map((item) => item.id === step.id ? edited : item))} />
      </fieldset>)}
    </div>
    <button type="button" className="button button-secondary" disabled={steps.length >= maxSteps} onClick={() => setSteps([...steps, newStep()])}>
      <Plus size={17} aria-hidden="true" />Add step
    </button>
  </FormSection>;
}

export function CreateCase() {
  const [form, setForm] = useState(newCase);
  const [checked, setChecked] = useState(false);
  const [apiError, setApiError] = useState(null);
  const [saving, setSaving] = useState(false);
  const request = useRef(null);
  const navigate = useNavigate();
  useEffect(() => () => request.current?.abort(), []);

  const localErrors = checked ? validateCase(form) : {};
  const issues = apiError?.issues ?? [];
  const errors = { ...localErrors, ...Object.fromEntries(issues.map(({ field, message }) => [field, message])) };
  const hasErrors = Object.keys(errors).length > 0;

  function update(name, value) {
    setForm((previous) => ({ ...previous, [name]: value }));
    setApiError(null);
  }

  async function submit(event) {
    event.preventDefault();
    if (request.current) return;
    setChecked(true);
    setApiError(null);
    if (Object.keys(validateCase(form)).length) return;

    const controller = new AbortController();
    request.current = controller;
    setSaving(true);
    try {
      const saved = await createTestCase(casePayload(form), controller.signal);
      if (!controller.signal.aborted) navigate('/test-cases', { state: { savedCase: saved.name } });
    } catch (error) {
      if (!controller.signal.aborted) setApiError(error);
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setSaving(false);
    }
  }

  return <div className="form-page">
    <Link to="/test-cases" className="back-link"><ArrowLeft size={16} aria-hidden="true" />Test cases</Link>
    <PageHeading title="New test case" description="Choose how the runner should test your website and verify success." />
    <form noValidate onSubmit={submit}>
      {(hasErrors || apiError) && <div className="form-alert" role="alert">
        <AlertCircle size={20} aria-hidden="true" />
        <div><strong>{apiError?.message ?? 'Check the highlighted fields before saving.'}</strong>
          {issues.length > 0 && <ul>{[...new Set(issues.map(({ message }) => message))].map((message) => <li key={message}>{message}</li>)}</ul>}
        </div>
      </div>}
      <fieldset className="form-sections" disabled={saving}>
        <legend className="sr-only">Test case configuration</legend>
        <FormSection title="Test details">
          <div className="details-fields">
            <FormField label="Test name" name="name" value={form.name} error={errors.name} aria-required="true"
              onChange={(event) => update('name', event.target.value)} placeholder="Dashboard sign-in" maxLength={120} />
            <FormField label="Website URL" name="base_url" type="url" value={form.base_url} error={errors.base_url} aria-required="true"
              onChange={(event) => update('base_url', event.target.value)} placeholder="http://localhost:5173" autoComplete="off"
              hint="Use http://localhost:5173 for local demo runs." />
          </div>
          <ModeOptions mode={form.mode} onChange={(event) => update('mode', event.target.value)} />
        </FormSection>
        {form.mode === 'ai' ? <FormSection title="Test goal">
          <FormField as="textarea" label="Plain-English goal" name="goal" value={form.goal} error={errors.goal} aria-required="true"
            onChange={(event) => update('goal', event.target.value)} placeholder="Sign in using the login placeholders, then check that the Dashboard appears." maxLength={2000} rows={4} />
        </FormSection> : <StructuredSteps steps={form.steps} errors={errors} setSteps={(steps) => update('steps', steps)} />}
        <FormSection title="Success assertion" description="The runner independently verifies this condition for the test to pass.">
          <StepEditor step={form.success_step} prefix="success_step" errors={errors} verificationOnly onChange={(step) => update('success_step', step)} />
        </FormSection>
      </fieldset>
      <div className="form-actions">
        <Link to="/test-cases" className="button button-secondary">Cancel</Link>
        <button type="submit" className="button button-primary" disabled={saving}><Check size={18} aria-hidden="true" />{saving ? 'Saving…' : 'Save test case'}</button>
      </div>
    </form>
  </div>;
}

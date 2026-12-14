import { CheckCircle2, ListChecks, Play, SearchX, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { SearchField, SelectFilter } from '../components/Filters.jsx';
import { EmptyState, ModeBadge, NewCaseLink, PageHeading, ResourceState } from '../components/Shared.jsx';
import { listTestCases, startRun } from '../lib/api.js';
import { actions } from '../lib/caseForm.js';
import { formatDate, modeLabels } from '../lib/display.js';
import { useResource } from '../lib/useResource.js';

function CasesTable({ cases, onRun, submitting }) {
  return <div className="table-scroll" tabIndex={0} role="region" aria-label="Saved test cases table">
    <table className="data-table cases-table">
      <thead><tr><th scope="col">Test case</th><th scope="col">Run</th><th scope="col">Execution mode</th><th scope="col">Success assertion</th><th scope="col">Created</th></tr></thead>
      <tbody>{cases.map((item) => <tr key={item.id}>
        <th scope="row"><strong>{item.name}</strong><span className="row-meta url-meta">{item.base_url}</span></th>
        <td><button className="button button-secondary run-test-button" type="button"
          aria-label={`Run test ${item.name}`} disabled={submitting !== null} onClick={() => onRun(item.id)}>
          <Play size={14} aria-hidden="true" />{submitting === item.id ? 'Starting…' : 'Run Test'}
        </button></td>
        <td><ModeBadge mode={item.mode} /></td>
        <td>{actions[item.success_step.action]}</td>
        <td className="table-date"><time dateTime={item.created_at}>{formatDate(item.created_at)}</time></td>
      </tr>)}</tbody>
    </table>
  </div>;
}

export function TestCases() {
  const resource = useResource(listTestCases);
  const { state, pathname } = useLocation();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [mode, setMode] = useState('all');
  const [submitting, setSubmitting] = useState(null);
  const [runError, setRunError] = useState(null);
  const admission = useRef(null);
  useEffect(() => () => admission.current?.abort(), []);

  async function runTest(caseId) {
    if (admission.current) return;
    const controller = new AbortController();
    admission.current = controller;
    setSubmitting(caseId);
    setRunError(null);
    try {
      const run = await startRun(caseId, controller.signal);
      if (!controller.signal.aborted) navigate(`/test-runs/${encodeURIComponent(run.id)}`, { state: { run } });
    } catch (error) {
      if (!controller.signal.aborted) setRunError(error);
    } finally {
      admission.current = null;
      if (!controller.signal.aborted) setSubmitting(null);
    }
  }

  const matched = resource.data?.filter((item) => {
    const term = query.trim().toLowerCase();
    return (mode === 'all' || item.mode === mode) && `${item.name} ${item.base_url}`.toLowerCase().includes(term);
  });

  return <>
    <PageHeading title="Test cases" description="Create and manage the tests saved in this workspace."><NewCaseLink /></PageHeading>
    {state?.savedCase && <div className="success-notice" role="status">
      <CheckCircle2 size={19} aria-hidden="true" /><span><strong>{state.savedCase}</strong> was saved.</span>
      <button type="button" aria-label="Dismiss success message" className="icon-button" onClick={() => navigate(pathname, { replace: true })}>
        <X size={18} aria-hidden="true" />
      </button>
    </div>}
    {runError && <div className="form-alert" role="alert">
      <div><strong>Could not start the test</strong><p>{runError.message}</p></div>
    </div>}
    {matched ? <section className="panel" aria-labelledby="saved-cases-title">
      <div className="panel-heading list-heading"><div><h2 id="saved-cases-title">Saved test cases</h2><p>{matched.length} of {resource.data.length} cases</p></div>
        <div className="filter-bar">
          <SearchField value={query} onChange={setQuery} label="Search test cases" placeholder="Search test cases…" />
          <SelectFilter value={mode} onChange={setMode} label="Filter by execution mode" options={{ all: 'All modes', ...modeLabels }} />
        </div>
      </div>
      {matched.length > 0 ? <CasesTable cases={matched} onRun={runTest} submitting={submitting} /> : (resource.data.length > 0
        ? <EmptyState icon={SearchX} title="No matching cases" description="Try a different search or execution mode." />
        : <EmptyState icon={ListChecks} title="No test cases yet" description="Create an AI-assisted or structured test case to get started."><NewCaseLink /></EmptyState>)}
    </section> : <ResourceState resource={resource} label="test cases" />}
  </>;
}

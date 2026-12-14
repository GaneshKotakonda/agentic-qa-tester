import { ArrowLeft, ListChecks, RefreshCw } from 'lucide-react';
import { Link, useLocation, useParams } from 'react-router-dom';
import { EmptyState, ModeBadge, PageHeading, ResourceState, StatusBadge } from '../components/Shared.jsx';
import { RunEvidence } from '../components/RunEvidence.jsx';
import { actions } from '../lib/caseForm.js';
import { formatCode, formatDate, formatDuration, shortId } from '../lib/display.js';
import { isActiveRun, useRunDetails } from '../lib/useRunDetails.js';

const outcomes = { passed: 'PASS', failed: 'FAIL', inconclusive: 'INCONCLUSIVE' };

function RunSummary({ run }) {
  const details = [
    ['Run ID', <code>{run.id}</code>],
    ['Execution mode', run.mode ? <ModeBadge mode={run.mode} /> : '—'],
    ['Verification', formatCode(run.verification)],
    ['Duration', formatDuration(run.duration_ms)],
    ['Started', formatDate(run.started_at)],
    ['Finished', formatDate(run.finished_at)],
    ['Error code', formatCode(run.error_code)],
    ['Source', run.ci ? 'Imported from GitHub CI' : 'Local execution'],
  ];
  if (run.ci) {
    const ci = run.ci;
    const repository = ci.repository.split('/').map(encodeURIComponent).join('/');
    const github = `https://github.com/${repository}`;
    details.push(
      ['Repository', ci.repository],
      ['Pull request', <a className="forward-link" href={`${github}/pull/${encodeURIComponent(ci.pr_number)}`}>#{ci.pr_number}</a>],
      ['Commit SHA', <code>{ci.commit_sha}</code>],
      ['GitHub run', <a className="forward-link" href={`${github}/actions/runs/${encodeURIComponent(ci.github_run_id)}`}>
        {ci.github_run_id} · attempt {ci.run_attempt}
      </a>],
    );
  } else {
    details.push(['Test case ID', <code>{run.test_case_id}</code>]);
  }
  return <section className="panel run-summary" aria-labelledby="summary-title">
    <div className="run-summary-heading">
      <h2 id="summary-title">Execution summary</h2>
      <span role="status" aria-label="Run status"><StatusBadge status={run.status} label={outcomes[run.status]} /></span>
    </div>
    <dl>{details.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {isActiveRun(run.status) && <p className="run-progress">This page updates automatically while the test is active.</p>}
  </section>;
}

function RunSteps({ steps }) {
  return <section className="panel" aria-labelledby="run-steps-title">
    <div className="panel-heading"><div><h2 id="run-steps-title">Step results</h2><p>{steps.length} recorded steps</p></div></div>
    {steps.length > 0 ? <div className="table-scroll" tabIndex={0} role="region" aria-label="Step results table">
      <table className="data-table steps-table">
        <thead><tr><th scope="col">Step</th><th scope="col">Status</th><th scope="col">Duration</th><th scope="col">Error code</th></tr></thead>
        <tbody>{steps.map((step) => <tr key={step.step_index}>
          <th scope="row"><strong>{step.step_index}. {actions[step.action] ?? step.action}</strong></th>
          <td><StatusBadge status={step.status} /></td><td>{formatDuration(step.duration_ms)}</td><td>{formatCode(step.error_code)}</td>
        </tr>)}</tbody>
      </table>
    </div> : <EmptyState icon={ListChecks} title="No step results" description="There are no recorded steps for this run." />}
  </section>;
}

export function RunDetails() {
  const { runId } = useParams();
  const { state } = useLocation();
  const acceptedRun = state?.run?.id === runId ? state.run : null;
  return <RunView key={runId} runId={runId} acceptedRun={acceptedRun} />;
}

function RunView({ runId, acceptedRun }) {
  const resource = useRunDetails(runId, acceptedRun);
  const run = resource.data;
  return <>
    <Link to="/test-runs" className="back-link"><ArrowLeft size={16} aria-hidden="true" />Test runs</Link>
    <PageHeading title={run?.case_name ?? `Run ${shortId(runId)}`} description={run ? `Created ${formatDate(run.created_at)}` : 'Inspect execution and verification results.'}>
      <button type="button" className="button button-secondary" disabled={resource.loading} onClick={resource.reload}>
        <RefreshCw size={17} aria-hidden="true" />Refresh run
      </button>
    </PageHeading>
    {run ? <div className="page-stack">
      {resource.error && <ResourceState resource={resource} label="latest run status" />}
      <RunSummary run={run} /><RunSteps steps={run.steps ?? []} />{!run.ci && <RunEvidence run={run} />}
    </div>
      : <ResourceState resource={resource} label="run details" />}
  </>;
}

import { Activity, ChartNoAxesCombined, CircleAlert, History, ListChecks } from 'lucide-react';
import { getOverview } from '../lib/api.js';
import { getBreakdown, statusLabels } from '../lib/display.js';
import { useResource } from '../lib/useResource.js';
import { RunTable } from '../components/RunTable.jsx';
import { EmptyState, ForwardLink, NewCaseLink, PageHeading, ResourceState } from '../components/Shared.jsx';

function Metric({ label, value, supporting, icon: Icon, tone }) {
  return <article className="panel metric">
    <div className="metric-heading"><h2>{label}</h2><span className={`metric-icon metric-${tone}`}><Icon size={19} aria-hidden="true" /></span></div>
    <p className="metric-value">{value}</p><p className="metric-supporting">{supporting}</p>
  </article>;
}

function Outcomes({ breakdown }) {
  const { segments, completed } = breakdown;
  const fill = completed
    ? `conic-gradient(${segments.map(({ color, start, end }) => `${color} ${start}% ${end}%`).join(', ')})`
    : 'var(--soft-neutral)';
  return <section className="panel outcomes" aria-labelledby="outcomes-title">
    <div className="panel-heading"><div><h2 id="outcomes-title">Run outcomes</h2><p>Results from completed runs</p></div></div>
    <div className="outcomes-content">
      <div className="donut" style={{ background: fill }} aria-hidden="true">
        <div className="donut-center"><strong>{completed}</strong><span>Completed</span></div>
      </div>
      <ul className="outcome-legend" aria-label={`${completed} completed runs`}>
        {segments.map(({ status, color, count }) => <li key={status}>
          <span className="legend-dot" style={{ background: color }} aria-hidden="true" />
          <span>{statusLabels[status]}</span><strong>{count}</strong>
        </li>)}
      </ul>
    </div>
  </section>;
}

export function Dashboard() {
  const overview = useResource(getOverview);
  const { data } = overview;
  return <>
    <PageHeading title="Overview" description="Track your test cases, recent runs, and QA outcomes."><NewCaseLink /></PageHeading>
    {!data ? <ResourceState resource={overview} label="workspace overview" /> : <DashboardContent {...data} />}
  </>;
}

function DashboardContent({ cases, runs }) {
  const breakdown = getBreakdown(runs);
  const { counts, completed, active } = breakdown;
  const aiCases = cases.filter((item) => item.mode === 'ai').length;
  const names = new Map(cases.map(({ id, name }) => [id, name]));
  const passRate = completed ? `${Math.round((100 * counts.passed) / completed)}%` : '—';

  return <>
    <section aria-label="Workspace metrics" className="metric-grid">
      <Metric label="Test cases" value={cases.length} supporting={`${aiCases} AI-assisted · ${cases.length - aiCases} structured`} icon={ListChecks} tone="violet" />
      <Metric label="Total runs" value={runs.length} supporting={`${active} queued or running`} icon={Activity} tone="blue" />
      <Metric label="Pass rate" value={passRate} supporting={`${counts.passed} of ${completed} completed runs`} icon={ChartNoAxesCombined} tone="green" />
      <Metric label="Needs review" value={counts.failed + counts.inconclusive} supporting={`${counts.failed} failed · ${counts.inconclusive} inconclusive`} icon={CircleAlert} tone="amber" />
    </section>
    <div className="dashboard-panels">
      <section className="panel recent-runs" aria-labelledby="recent-runs-title">
        <div className="panel-heading">
          <div><h2 id="recent-runs-title">Recent runs</h2><p>Latest test execution activity</p></div>
          <ForwardLink to="/test-runs">View all runs</ForwardLink>
        </div>
        {runs.length ? <RunTable runs={runs.slice(0, 6)} names={names} compact /> : <EmptyState
          icon={History} title="No runs yet" description="Start a run from a saved test case to see its outcome here."
        ><ForwardLink to="/test-cases">View test cases</ForwardLink></EmptyState>}
      </section>
      <Outcomes breakdown={breakdown} />
    </div>
  </>;
}

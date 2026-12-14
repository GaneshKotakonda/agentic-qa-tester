import { History, RefreshCw, SearchX } from 'lucide-react';
import { useState } from 'react';
import { SearchField, SelectFilter } from '../components/Filters.jsx';
import { RunTable } from '../components/RunTable.jsx';
import { EmptyState, ForwardLink, PageHeading, ResourceState } from '../components/Shared.jsx';
import { getOverview } from '../lib/api.js';
import { statusLabels } from '../lib/display.js';
import { useResource } from '../lib/useResource.js';

export function TestRuns() {
  const resource = useResource(getOverview);
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('all');
  const [source, setSource] = useState('all');
  const names = new Map(resource.data?.cases.map(({ id, name }) => [id, name]));
  const matched = resource.data?.runs.filter((run) => {
    const term = query.trim().toLowerCase();
    const description = [run.case_name, names.get(run.test_case_id), run.test_case_id, run.id,
      run.ci?.repository, run.ci && `#${run.ci.pr_number}`, run.ci?.commit_sha].filter(Boolean).join(' ');
    return (status === 'all' || run.status === status)
      && (source === 'all' || (run.source ?? 'local') === source)
      && description.toLowerCase().includes(term);
  });

  return <>
    <PageHeading title="Test runs" description="Review execution history and inspect individual results.">
      <button type="button" className="button button-secondary" disabled={resource.loading} onClick={resource.reload}>
        <RefreshCw size={17} aria-hidden="true" />Refresh runs
      </button>
    </PageHeading>
    {matched ? <section className="panel" aria-labelledby="run-history-title">
      <div className="panel-heading list-heading"><div><h2 id="run-history-title">Run history</h2><p>{matched.length} of {resource.data.runs.length} runs</p></div>
        <div className="filter-bar">
          <SearchField value={query} onChange={setQuery} label="Search test runs" placeholder="Search by case or run ID…" />
          <SelectFilter value={status} onChange={setStatus} label="Filter by status" options={{ all: 'All statuses', ...statusLabels }} />
          <SelectFilter value={source} onChange={setSource} label="Filter by source" options={{ all: 'All sources', local: 'Local', github_ci: 'GitHub CI' }} />
        </div>
      </div>
      {matched.length > 0 ? <RunTable runs={matched} names={names} /> : (resource.data.runs.length > 0
        ? <EmptyState icon={SearchX} title="No matching runs" description="Try a different search or filter." />
        : <EmptyState icon={History} title="No runs yet" description="Start a run from a saved test case to see it here.">
          <ForwardLink to="/test-cases">View test cases</ForwardLink>
        </EmptyState>)}
    </section> : <ResourceState resource={resource} label="run history" />}
  </>;
}

import { ChevronRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import { formatDate, shortId } from '../lib/display.js';
import { StatusBadge } from './Shared.jsx';

export function RunTable({ runs, names, compact = false }) {
  return <div className="table-scroll" tabIndex={0} role="region" aria-label={compact ? 'Recent runs table' : 'Run history table'}>
    <table className="data-table run-table">
      <thead><tr>
        <th scope="col">Test case</th><th scope="col">Status</th><th scope="col">Created</th>
      </tr></thead>
      <tbody>{runs.map((run) => {
        const caseName = run.case_name ?? names.get(run.test_case_id) ?? `Case ${shortId(run.test_case_id ?? run.id)}`;
        return <tr key={run.id}>
          <th scope="row">
            <Link className="run-link" to={`/test-runs/${encodeURIComponent(run.id)}`} aria-label={`View run ${shortId(run.id)} for ${caseName}`}>
              <strong>{caseName}<ChevronRight size={14} aria-hidden="true" /></strong>
              <span className="row-meta">
                {run.ci ? `GitHub CI · ${run.ci.repository} #${run.ci.pr_number}` : `Local · Run ${shortId(run.id)}`}
              </span>
            </Link>
          </th>
          <td><StatusBadge status={run.status} /></td>
          <td className="table-date"><time dateTime={run.created_at}>{formatDate(run.created_at)}</time></td>
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

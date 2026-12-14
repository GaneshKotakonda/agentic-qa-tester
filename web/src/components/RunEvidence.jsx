import { Download, FileJson } from 'lucide-react';
import { useState } from 'react';
import { runArtifactUrl } from '../lib/api.js';
import { isActiveRun } from '../lib/useRunDetails.js';

function FailureScreenshot({ url }) {
  const [missing, setMissing] = useState(false);
  if (missing) return <p role="status">Screenshot is missing or expired. Refresh the run to check for other evidence.</p>;
  return <a className="evidence-preview" href={url} target="_blank" rel="noreferrer" aria-label="Open failure screenshot">
    <img src={url} alt="Masked browser screenshot at end of run" onError={() => setMissing(true)} />
  </a>;
}

function EvidenceLink({ runId, filename, icon: Icon, children }) {
  return <a className="button button-secondary" href={runArtifactUrl(runId, filename)} target="_blank" rel="noreferrer">
    <Icon size={16} aria-hidden="true" />{children}
  </a>;
}

export function RunEvidence({ run }) {
  const files = new Set(run.artifacts ?? []);
  const hasBrowserEvidence = files.has('failure.png') || files.has('trace.zip');
  return <section className="panel" aria-labelledby="run-evidence-title">
    <div className="panel-heading"><div><h2 id="run-evidence-title">Evidence</h2><p>Browser diagnostics and result files for this run</p></div></div>
    <div className="run-evidence">
      {isActiveRun(run.status) ? <p>Evidence becomes available after the run finishes.</p>
        : !hasBrowserEvidence && <p>No browser evidence is available. It may not have been captured or may have expired.</p>}
      {files.has('failure.png') && <FailureScreenshot url={runArtifactUrl(run.id, 'failure.png')} />}
      {files.has('trace.zip') && <p>The trace contains final diagnostic checks. Open the downloaded ZIP with the local Playwright Trace Viewer.</p>}
      <div className="evidence-actions">
        {files.has('trace.zip') && <EvidenceLink runId={run.id} filename="trace.zip" icon={Download}>Download Playwright trace</EvidenceLink>}
        {files.has('result.json') && <EvidenceLink runId={run.id} filename="result.json" icon={FileJson}>Download result JSON</EvidenceLink>}
      </div>
    </div>
  </section>;
}

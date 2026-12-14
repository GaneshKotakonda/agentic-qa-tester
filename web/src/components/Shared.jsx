import {
  AlertCircle, ArrowRight, Check, CircleMinus, Clock, FlaskConical, Loader, Plus, X,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { modeLabels, statusLabels } from '../lib/display.js';

const statusIcons = { passed: Check, failed: X, inconclusive: CircleMinus, queued: Clock, running: Loader };

export function PageHeading({ title, description, children }) {
  return <div className="page-heading">
    <div><h1>{title}</h1><p>{description}</p></div>
    {children}
  </div>;
}

export function NewCaseLink() {
  return <Link className="button button-primary" to="/test-cases/new"><Plus size={18} aria-hidden="true" />New test case</Link>;
}

export function StatusBadge({ status, label = statusLabels[status] ?? status }) {
  const Icon = statusIcons[status] ?? CircleMinus;
  return <span className={`status-badge status-${status}`}>
    <Icon size={13} strokeWidth={2.4} aria-hidden="true" />{label}
  </span>;
}

export function ModeBadge({ mode }) {
  return <span className={`mode-badge mode-${mode}`}>{modeLabels[mode] ?? mode}</span>;
}

export function EmptyState({ icon: Icon = FlaskConical, title, description, children }) {
  return <div className="empty-state">
    <div className="empty-icon"><Icon size={23} aria-hidden="true" /></div>
    <h3>{title}</h3><p>{description}</p>
    {children}
  </div>;
}

export function ResourceState({ resource, label }) {
  if (resource.loading) return <div className="panel loading-state" role="status">
    <Loader size={19} aria-hidden="true" />Loading {label}…
  </div>;
  if (resource.error) return <div className="panel failure-state" role="alert">
    <AlertCircle size={21} aria-hidden="true" />
    <div><strong>Unable to load {label}</strong><p>{resource.error.message}</p></div>
    <button type="button" className="button button-secondary" onClick={resource.reload}>Try again</button>
  </div>;
  return null;
}

export function ForwardLink({ to, children }) {
  return <Link to={to} className="forward-link">{children}<ArrowRight size={15} aria-hidden="true" /></Link>;
}

import { ChevronRight, FlaskConical, History, LayoutGrid, ListChecks, Terminal } from 'lucide-react';
import { useEffect } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import { getHealth } from '../lib/api.js';
import { useResource } from '../lib/useResource.js';

const navigation = [
  { to: '/', label: 'Overview', icon: LayoutGrid },
  { to: '/test-cases', label: 'Test cases', icon: ListChecks },
  { to: '/test-runs', label: 'Test runs', icon: History },
];

function Brand() {
  return <Link to="/" className="brand">
    <span className="brand-icon"><FlaskConical size={20} aria-hidden="true" /></span>
    <span>Agentic<span className="brand-accent"> QA</span></span>
  </Link>;
}

function Navigation({ className }) {
  return <nav aria-label="Workspace" className={className}>
    {navigation.map(({ to, label, icon: Icon }) => (
      <NavLink key={to} to={to} end={to === '/'}>
        <Icon size={18} aria-hidden="true" />
        <span>{label}</span>
      </NavLink>
    ))}
  </nav>;
}

function Header() {
  const { pathname } = useLocation();
  const { loading, error, reload } = useResource(getHealth);
  useEffect(() => {
    const interval = window.setInterval(() => {
      if (!document.hidden) reload();
    }, 30_000);
    return () => window.clearInterval(interval);
  }, [reload]);
  const section = navigation.find(({ to }) => to === pathname || (to !== '/' && pathname.startsWith(`${to}/`)));
  const detail = pathname === '/test-cases/new' ? 'New case' : 'Run details';
  let connection = 'API connected';
  if (loading) connection = 'Checking API';
  else if (error) connection = 'API unavailable';

  return <header className="topbar">
    <div className="mobile-brand"><Brand /></div>
    <nav aria-label="Breadcrumb" className="breadcrumbs">
      <span>Workspace</span><ChevronRight aria-hidden="true" size={14} />
      {section && pathname !== section.to
        ? <><Link to={section.to}>{section.label}</Link><ChevronRight aria-hidden="true" size={14} /><strong>{detail}</strong></>
        : <strong>{section?.label ?? 'Page not found'}</strong>}
    </nav>
    <span className={`connection ${loading ? 'connection-pending' : ''} ${error ? 'connection-offline' : ''}`} role="status">
      <span className="connection-dot" aria-hidden="true" />{connection}
    </span>
  </header>;
}

export function Layout() {
  return <div className="app-shell">
    <a className="skip-link" href="#main-content">Skip to content</a>
    <aside className="sidebar" aria-label="Sidebar">
      <Brand />
      <div className="sidebar-workspace">Workspace</div>
      <Navigation className="sidebar-nav" />
      <div className="sidebar-footer">
        <span className="terminal-icon"><Terminal size={17} aria-hidden="true" /></span>
        <div><strong>Local workspace</strong><span>QA environment</span></div>
      </div>
    </aside>
    <div className="app-body">
      <Header />
      <Navigation className="mobile-nav" />
      <main id="main-content" className="page" tabIndex={-1}><Outlet /></main>
    </div>
  </div>;
}

import { Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout.jsx';
import { ForwardLink, PageHeading } from './components/Shared.jsx';
import { CreateCase } from './pages/CreateCase.jsx';
import { Dashboard } from './pages/Dashboard.jsx';
import { RunDetails } from './pages/RunDetails.jsx';
import { TestCases } from './pages/TestCases.jsx';
import { TestRuns } from './pages/TestRuns.jsx';

export function App() {
  return <Routes>
    <Route element={<Layout />}>
      <Route index element={<Dashboard />} />
      <Route path="test-cases" element={<TestCases />} />
      <Route path="test-cases/new" element={<CreateCase />} />
      <Route path="test-runs" element={<TestRuns />} />
      <Route path="test-runs/:runId" element={<RunDetails />} />
      <Route path="*" element={<PageHeading title="Page not found" description="This address does not match a dashboard page."><ForwardLink to="/">Go to overview</ForwardLink></PageHeading>} />
    </Route>
  </Routes>;
}

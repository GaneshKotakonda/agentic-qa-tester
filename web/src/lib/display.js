export const statusLabels = {
  passed: 'Passed', failed: 'Failed', inconclusive: 'Inconclusive', queued: 'Queued', running: 'Running',
};
export const modeLabels = { ai: 'AI-assisted', structured: 'Structured' };
export const terminalStatuses = ['passed', 'failed', 'inconclusive'];
const statusColors = { passed: '#189766', failed: '#e66c75', inconclusive: '#dba140' };

const dates = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
export const formatDate = (value) => value ? dates.format(new Date(value)) : '—';
export const shortId = (id) => id.slice(0, 8);
export const formatCode = (code) => code ? code.replaceAll('_', ' ') : '—';
export const formatDuration = (ms) => {
  if (ms == null) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
};

export function getBreakdown(runs) {
  const counts = { passed: 0, failed: 0, inconclusive: 0 };
  runs.forEach(({ status }) => {
    if (Object.hasOwn(counts, status)) counts[status] += 1;
  });
  const completed = counts.passed + counts.failed + counts.inconclusive;
  let position = 0;
  const segments = terminalStatuses.map((status) => {
    const start = position;
    const count = counts[status];
    const color = statusColors[status];
    const percent = completed ? (count / completed) * 100 : 0;
    position += percent;
    return { status, count, color, start, end: position };
  });
  return { counts, completed, segments, active: runs.length - completed };
}

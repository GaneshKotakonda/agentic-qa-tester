import { useEffect, useRef, useState } from 'react';
import { getRun } from './api.js';

const POLL_MS = 1000;
const RETRY_MS = 3000;

export function isActiveRun(status) {
  return status === 'queued' || status === 'running';
}

export function useRunDetails(runId, acceptedRun) {
  const [run, setRun] = useState(acceptedRun);
  const [error, setError] = useState(null);
  const [revision, setRevision] = useState(0);
  const status = useRef(acceptedRun?.status);

  useEffect(() => {
    const controller = new AbortController();
    let timer;

    async function update() {
      try {
        const next = await getRun(runId, controller.signal);
        if (controller.signal.aborted) return;
        status.current = next.status;
        setRun(next);
        setError(null);
        if (isActiveRun(next.status)) timer = setTimeout(update, POLL_MS);
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(failure);
        if (isActiveRun(status.current) && (!failure.status || failure.status >= 500)) {
          timer = setTimeout(update, RETRY_MS);
        }
      }
    }

    // Show the accepted queued state before the first status request.
    if (acceptedRun && revision === 0) timer = setTimeout(update, POLL_MS);
    else update();

    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [runId, acceptedRun, revision]);

  return {
    data: run, error, loading: !run && !error,
    reload: () => setRevision((current) => current + 1),
  };
}

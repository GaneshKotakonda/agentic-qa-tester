import { useCallback, useEffect, useState } from 'react';

export function useResource(load) {
  const [version, setVersion] = useState(0);
  const [state, setState] = useState(null);
  const reload = useCallback(() => setVersion((current) => current + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setState({ load, version, data, error: null });
      },
      (error) => {
        if (!controller.signal.aborted) setState({ load, version, data: null, error });
      },
    );
    return () => controller.abort();
  }, [load, version]);

  const loading = state?.load !== load || state?.version !== version;
  return {
    loading,
    data: loading ? null : state.data,
    error: loading ? null : state.error,
    reload,
  };
}

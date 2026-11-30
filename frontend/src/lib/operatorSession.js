export function retainOperator(current, next, subject, error) {
  const retryable = error?.code === 'local_engine_unavailable'
    || error?.name === 'TimeoutError'
    || error?.status >= 500;
  if (!retryable || !current.operator || current.subject !== subject) return next;
  return { ...current, loading: false, error: next.error };
}

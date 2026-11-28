export function editableStep(step = {}) {
  return {
    ...step,
    name: step.name ?? '',
    method: step.method ?? 'GET',
    path: step.path ?? '/',
    expected_status: step.expected_status ?? 200,
    extract_json_key: step.extract_json_key ?? '',
    body: step.body ?? '',
    headersText: step.headers && Object.keys(step.headers).length ? JSON.stringify(step.headers, null, 2) : '',
  };
}

export function submittedStep({ headersText, ...step }, index) {
  let headers;
  try {
    headers = headersText.trim() ? JSON.parse(headersText) : {};
  } catch {
    throw new Error(`Step ${index + 1} headers need a JSON object.`);
  }
  if (!headers || typeof headers !== 'object' || Array.isArray(headers) || Object.values(headers).some(value => typeof value !== 'string')) {
    throw new Error(`Step ${index + 1} header values must be strings.`);
  }
  return { ...step, headers, body: step.body || null, expected_status: Number(step.expected_status) };
}

export function retainRuntimeInputs(saved, submitted) {
  return saved.map((step, index) => ({
    ...step,
    path: submitted[index].path,
    body: submitted[index].body,
    headers: { ...step.headers, ...submitted[index].headers },
  }));
}

// Relative URLs only: Vite proxies /api to the FastAPI server (see vite.config.js).

async function request(url) {
  let res;
  try {
    res = await fetch(url);
  } catch {
    throw new Error('Could not reach the QuantEdge API. Is it running on port 8000?');
  }
  const body = await res.json().catch(() => ({}));
  if (res.ok) return body;
  const detail = typeof body.detail === 'string' ? body.detail : null;
  const err = new Error(
    detail ??
      (res.status >= 500
        ? 'The API could not read HBase. Check that the SSH tunnel to the cluster is open.'
        : 'Something went wrong. Please try again.'),
  );
  err.status = res.status;
  throw err;
}

const q = (params) => new URLSearchParams(params).toString();
const sidPath = (sid) => `/api/v1/strategies/${encodeURIComponent(sid)}`;

export const fetchHealth = () => request('/health');
export const fetchStrategies = () => request('/api/v1/strategies');
export const fetchDashboard = (root) => request(`/api/v1/dashboard?${q({ root })}`);
export const fetchPerformance = (sid, root, split) => request(`${sidPath(sid)}/performance?${q({ root, split })}`);
export const fetchRegime = (sid, root, split) => request(`${sidPath(sid)}/regime-performance?${q({ root, split })}`);
export const fetchLoss = (sid, root, split) => request(`${sidPath(sid)}/loss-analysis?${q({ root, split })}`);
export const fetchTrades = (sid, root, extra = {}) =>
  request(`${sidPath(sid)}/trades?${q({ root, limit: 20000, ...extra })}`);
export const fetchBars = (root, session_date) => request(`/api/v1/market/bars?${q({ root, session_date })}`);
export const fetchMarketState = (root) => request(`/api/v1/market/regime?${q({ root })}`);
export const fetchSignals = (root) => request(`/api/v1/signals/latest?${q({ root })}`);
export const fetchSystem = () => request('/api/v1/system/status');

// Batch trades plus any speed-layer trades the API returns, as one list.
export function allTrades(resp) {
  return [...(resp.batch ?? []), ...(resp.speed ?? [])];
}

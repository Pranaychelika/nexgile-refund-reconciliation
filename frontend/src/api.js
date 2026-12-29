const JSON_HEADERS = { 'Content-Type': 'application/json' };

async function request(url, options = {}) {
  const res = await fetch(url, {
    headers: JSON_HEADERS,
    ...options,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch {
      // ignore non-JSON error
    }
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  getHealth: () => request('/api/health'),
  getSummary: () => request('/api/summary'),
  getCauses: () => request('/api/causes'),
  getRemediation: () => request('/api/remediation'),
  getTransactions: ({ cause = 'all', search = '', tier = 'all', limit = 50, offset = 0, sort = 'delta_desc' } = {}) => {
    const params = new URLSearchParams({
      cause,
      search,
      tier,
      limit: String(limit),
      offset: String(offset),
      sort,
    });
    return request(`/api/transactions?${params.toString()}`);
  },
  runReconcile: () => request('/api/reconcile', { method: 'POST' }),
};

export function formatUSD(value) {
  const num = Number(value ?? 0);
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num);
}

export function formatNumber(value) {
  return new Intl.NumberFormat('en-US').format(Number(value ?? 0));
}

export function formatTimestamp(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('en-US', {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    timeZone: 'UTC',
    timeZoneName: 'short',
  });
}

export const CAUSE_COLORS = {
  double_refunds: '#f97316',
  blind_retries_and_crashes: '#fb923c',
  oct_31_utc_cutoff: '#a1a1aa',
  eur_fx_stale_rate: '#52525b',
  double_refund: '#f97316',
  timeout_retry: '#fb923c',
  worker_crash: '#fdba74',
  utc_cutoff: '#a1a1aa',
  fx_stale_rate: '#71717a',
};

export const CAUSE_LABELS = {
  all: 'All Causes',
  double_refunds: 'Double Refunds',
  blind_retries_and_crashes: 'Blind Retries & Crashes',
  timeout_retry: 'Timeouts Only',
  worker_crash: 'Worker Crashes Only',
  eur_fx_stale_rate: 'Stale EUR/USD FX',
  oct_31_utc_cutoff: 'Oct 31 UTC Cutoff',
};

export const TIER_LABELS = {
  write_off: 'Write-off (< $25)',
  contact: 'Contact ($25–$249.99)',
  urgent_contact: 'Urgent ($250+)',
  none: 'N/A',
};

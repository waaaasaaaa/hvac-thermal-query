const BASE = '/api/v1';

export class ApiError extends Error {
  constructor(status, payload) {
    super(payload?.message || `请求失败（HTTP ${status}）`);
    this.name = 'ApiError';
    this.status = status;
    this.code = payload?.code || 'UNKNOWN';
    this.detail = payload?.detail ?? null;
  }
}

async function request(path, options = {}) {
  let resp;
  try {
    resp = await fetch(BASE + path, {
      headers: { 'Content-Type': 'application/json' },
      ...options,
    });
  } catch (err) {
    throw new ApiError(0, { code: 'NETWORK_ERROR', message: '无法连接本地计算服务，请确认程序仍在运行' });
  }
  let payload = null;
  try {
    payload = await resp.json();
  } catch (err) {
    payload = { code: 'BAD_RESPONSE', message: `服务返回了无法解析的响应（HTTP ${resp.status}）` };
  }
  if (!resp.ok) throw new ApiError(resp.status, payload);
  return payload;
}

export const api = {
  health: () => request('/health'),
  meta: () => request('/meta'),
  get: (path) => request(path),
  post: (path, body) => request(path, { method: 'POST', body: JSON.stringify(body) }),
  lifecycle: () => request('/lifecycle'),
  setLifecycle: (closeOnLeave) => request('/lifecycle', {
    method: 'POST',
    body: JSON.stringify({ close_on_leave: closeOnLeave }),
  }),
};

export function lifecycleStreamUrl(conn) {
  return `${BASE}/lifecycle/stream?conn=${encodeURIComponent(conn)}`;
}

export function lifecycleLeaveUrl(conn) {
  return `${BASE}/lifecycle/leave?conn=${encodeURIComponent(conn)}`;
}

export function debounce(fn, wait = 250) {
  let timer = null;
  let lastArgs = null;
  const wrapped = (...args) => {
    lastArgs = args;
    clearTimeout(timer);
    timer = setTimeout(() => { timer = null; fn(...lastArgs); }, wait);
  };
  wrapped.flush = () => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
      fn(...lastArgs);
    }
  };
  wrapped.cancel = () => { clearTimeout(timer); timer = null; };
  return wrapped;
}
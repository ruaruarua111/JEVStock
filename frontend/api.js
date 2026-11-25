// Browser-side transport only. Tokens, SQL, research and ledger writes stay in Python.
const cache = new Map();
export const timings = [];
export function invalidate(prefix = "") {
  for (const key of cache.keys()) if (key.startsWith(prefix)) cache.delete(key);
}
export async function api(path, { method = "GET", body, fresh = false } = {}) {
  const now = performance.now();
  const previous = cache.get(path);
  if (
    method === "GET" &&
    !fresh &&
    previous &&
    Date.now() - previous.at < 30000
  )
    return previous.promise;
  const promise = (async () => {
    const response = await fetch(`/api/v1${path}`, {
      method,
      headers: {
        "Content-Type": "application/json",
        "X-JEVStock-Client": "web",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(65000),
    });
    timings.push({
      path: path.split("?")[0],
      ms: +(performance.now() - now).toFixed(1),
      status: response.status,
    });
    const data = await response.json();
    if (!response.ok) {
      const details = Array.isArray(data.detail)
        ? data.detail
            .map((d) => `${d.loc.slice(1).join(".")}: ${d.msg}`)
            .join("; ")
        : data.detail;
      const error = new Error(
        data.error?.message || details || `HTTP ${response.status}`,
      );
      error.status = response.status;
      throw error;
    }
    if (method !== "GET") invalidate();
    return data;
  })();
  if (method === "GET") {
    cache.set(path, { promise, at: Date.now() });
    promise.catch(() => cache.delete(path));
  }
  return promise;
}
export const post = (path, body) => api(path, { method: "POST", body });
export const requestKey = () => crypto.randomUUID();

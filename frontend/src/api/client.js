const BASE = import.meta.env.VITE_API_URL || "http://localhost:8000";
const API_TOKEN = import.meta.env.VITE_API_AUTH_TOKEN || "";

function authHeaders(extra = {}) {
  const headers = { ...extra };
  if (API_TOKEN) {
    headers["Authorization"] = `Bearer ${API_TOKEN}`;
  }
  return headers;
}

async function request(path, options = {}) {
  const res = await fetch(`${BASE}${path}`, {
    ...options,
    headers: authHeaders({ "Content-Type": "application/json", ...options.headers }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "Request failed");
  }
  return res.json();
}

export const api = {
  // Leads
  getLeads: (status) => {
    const params = new URLSearchParams({ limit: "100" });
    if (status) params.set("status", status);
    return request(`/api/leads?${params.toString()}`);
  },
  getLead: (id) => request(`/api/leads/${id}`),
  updateLead: (id, data) =>
    request(`/api/leads/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  blacklistLead: (id) =>
    request(`/api/leads/${id}`, { method: "DELETE" }),
  approveLead: (id, data) =>
    request(`/api/leads/${id}/approve`, { method: "POST", body: JSON.stringify(data) }),
  regeneratePitch: (id) =>
    request(`/api/leads/${id}/regenerate`, { method: "POST" }),
  getLeadEvents: (id) => request(`/api/leads/${id}/events`),

  // Pipeline
  importUrls: (urls, runPipeline = true) =>
    request("/api/pipeline/import", {
      method: "POST",
      body: JSON.stringify({ urls, run_pipeline: runPipeline }),
    }),
  importCsv: async (formData) => {
    const res = await fetch(`${BASE}/api/pipeline/import-csv`, {
      method: "POST",
      headers: authHeaders(),
      body: formData,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || "CSV import failed");
    }
    return res.json();
  },
  runPipeline: (leadId) =>
    request(`/api/pipeline/run/${leadId}`, { method: "POST" }),

  // Credentials
  getCredentials: () => request("/api/credentials"),
  addCredential: (data) =>
    request("/api/credentials", { method: "POST", body: JSON.stringify(data) }),
  toggleCredential: (id) =>
    request(`/api/credentials/${id}/toggle`, { method: "PATCH" }),

  // Suppression list
  getSuppressions: () => request("/api/suppression"),
  addSuppression: (email_or_domain, reason = "manual") =>
    request("/api/suppression", {
      method: "POST",
      body: JSON.stringify({ email_or_domain, reason }),
    }),

  // Stats
  getStats: () => request("/api/stats"),
};

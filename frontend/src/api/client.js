const BASE = import.meta.env.VITE_API_URL || "http://localhost:8000";

async function request(path, options = {}) {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...options.headers },
    ...options,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "Request failed");
  }
  return res.json();
}

export const api = {
  // Leads
  getLeads: (status) =>
    request(`/api/leads${status ? `?status=${status}` : ""}?limit=100`),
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
  importCsv: (formData) =>
    fetch(`${BASE}/api/pipeline/import-csv`, { method: "POST", body: formData }).then((r) =>
      r.json()
    ),
  runPipeline: (leadId) =>
    request(`/api/pipeline/run/${leadId}`, { method: "POST" }),

  // Credentials
  getCredentials: () => request("/api/credentials"),
  addCredential: (data) =>
    request("/api/credentials", { method: "POST", body: JSON.stringify(data) }),
  toggleCredential: (id) =>
    request(`/api/credentials/${id}/toggle`, { method: "PATCH" }),

  // Stats
  getStats: () => request("/api/stats"),
};

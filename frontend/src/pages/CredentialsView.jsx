import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";

export default function CredentialsView() {
  const [showForm, setShowForm] = useState(false);
  const qc = useQueryClient();

  const { data: creds = [], isLoading } = useQuery({
    queryKey: ["credentials"],
    queryFn: api.getCredentials,
  });

  const toggleMutation = useMutation({
    mutationFn: (id) => api.toggleCredential(id),
    onSuccess: () => qc.invalidateQueries(["credentials"]),
  });

  const addMutation = useMutation({
    mutationFn: (data) => api.addCredential(data),
    onSuccess: () => {
      qc.invalidateQueries(["credentials"]);
      setShowForm(false);
    },
  });

  const totalCapacity = creds.reduce((a, c) => a + (c.is_active && c.is_warmed_up ? c.daily_limit - c.sent_today : 0), 0);
  const totalSent = creds.reduce((a, c) => a + c.sent_today, 0);

  return (
    <div className="p-8 max-w-3xl mx-auto space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-bold text-zinc-100">Sending Inboxes</h2>
          <p className="text-sm text-zinc-500 mt-0.5">
            {totalSent} sent today · {totalCapacity} remaining across {creds.filter(c => c.is_active && c.is_warmed_up).length} active inboxes
          </p>
        </div>
        <button
          onClick={() => setShowForm(!showForm)}
          className="bg-emerald-500 hover:bg-emerald-400 text-zinc-900 font-bold text-sm py-2 px-4 rounded transition-colors"
        >
          + Add Inbox
        </button>
      </div>

      {/* Add form */}
      {showForm && <AddCredentialForm onSubmit={(d) => addMutation.mutate(d)} isPending={addMutation.isPending} />}

      {/* Credentials list */}
      {isLoading ? (
        <div className="text-zinc-500 text-sm">Loading...</div>
      ) : creds.length === 0 ? (
        <div className="bg-zinc-900 border border-zinc-800 rounded-xl p-8 text-center">
          <div className="text-zinc-600 text-sm">No inboxes configured yet. Add one above.</div>
        </div>
      ) : (
        <div className="space-y-3">
          {creds.map((cred) => (
            <div
              key={cred.id}
              className={`bg-zinc-900 border rounded-xl p-4 transition-opacity ${
                cred.is_active ? "border-zinc-800" : "border-zinc-800/50 opacity-60"
              }`}
            >
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-sm font-bold text-zinc-100">{cred.email_address}</div>
                  <div className="text-xs text-zinc-500 mt-0.5">{cred.label}</div>
                </div>
                <div className="flex items-center gap-3">
                  {/* Warm-up badge */}
                  <span className={`text-xs px-2 py-0.5 rounded ${cred.is_warmed_up ? "bg-emerald-500/20 text-emerald-400" : "bg-amber-500/20 text-amber-400"}`}>
                    {cred.is_warmed_up ? "warmed" : "warming"}
                  </span>
                  {/* Toggle */}
                  <button
                    onClick={() => toggleMutation.mutate(cred.id)}
                    className={`w-10 h-5 rounded-full transition-colors ${cred.is_active ? "bg-emerald-500" : "bg-zinc-700"}`}
                  >
                    <div className={`w-4 h-4 bg-white rounded-full shadow transition-transform mx-0.5 ${cred.is_active ? "translate-x-5" : ""}`} />
                  </button>
                </div>
              </div>

              {/* Capacity bar */}
              <div className="mt-3">
                <div className="flex justify-between text-xs text-zinc-500 mb-1">
                  <span>Daily capacity</span>
                  <span>{cred.sent_today} / {cred.daily_limit}</span>
                </div>
                <div className="h-1.5 bg-zinc-800 rounded-full overflow-hidden">
                  <div
                    className="h-full bg-emerald-500 rounded-full transition-all"
                    style={{ width: `${Math.min(100, (cred.sent_today / cred.daily_limit) * 100)}%` }}
                  />
                </div>
              </div>

              {/* Reputation */}
              <div className="mt-2 flex items-center gap-2 text-xs text-zinc-600">
                <span>Reputation:</span>
                <span className={cred.reputation_score > 70 ? "text-emerald-400" : cred.reputation_score > 40 ? "text-amber-400" : "text-red-400"}>
                  {cred.reputation_score}/100
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function AddCredentialForm({ onSubmit, isPending }) {
  const [form, setForm] = useState({
    label: "", email_address: "", display_name: "",
    smtp_host: "", smtp_port: 587, smtp_username: "", smtp_password: "",
    use_tls: true, imap_host: "", imap_port: 993,
    daily_limit: 25, is_warmed_up: false,
  });

  const field = (key) => ({
    value: form[key],
    onChange: (e) => setForm({ ...form, [key]: e.target.type === "checkbox" ? e.target.checked : e.target.value }),
  });

  const inputCls = "w-full bg-zinc-950 border border-zinc-700 rounded px-3 py-2 text-sm text-zinc-100 focus:outline-none focus:border-emerald-500";
  const labelCls = "block text-xs text-zinc-500 mb-1";

  return (
    <div className="bg-zinc-900 border border-zinc-800 rounded-xl p-6">
      <div className="text-sm font-bold text-zinc-300 mb-4">New Sending Inbox</div>
      <div className="grid grid-cols-2 gap-4">
        <div><label className={labelCls}>Label</label><input className={inputCls} {...field("label")} placeholder="outreach-01" /></div>
        <div><label className={labelCls}>Email Address</label><input className={inputCls} type="email" {...field("email_address")} /></div>
        <div><label className={labelCls}>Display Name (From:)</label><input className={inputCls} {...field("display_name")} placeholder="Alex from WebAgency" /></div>
        <div><label className={labelCls}>Daily Limit</label><input className={inputCls} type="number" {...field("daily_limit")} /></div>
        <div><label className={labelCls}>SMTP Host</label><input className={inputCls} {...field("smtp_host")} placeholder="smtp.google.com" /></div>
        <div><label className={labelCls}>SMTP Port</label><input className={inputCls} type="number" {...field("smtp_port")} /></div>
        <div><label className={labelCls}>SMTP Username</label><input className={inputCls} {...field("smtp_username")} /></div>
        <div><label className={labelCls}>SMTP Password</label><input className={inputCls} type="password" {...field("smtp_password")} /></div>
        <div><label className={labelCls}>IMAP Host (optional)</label><input className={inputCls} {...field("imap_host")} /></div>
        <div className="flex items-center gap-4 pt-4">
          <label className="flex items-center gap-2 text-sm text-zinc-400">
            <input type="checkbox" {...field("use_tls")} className="accent-emerald-500" /> Use TLS
          </label>
          <label className="flex items-center gap-2 text-sm text-zinc-400">
            <input type="checkbox" {...field("is_warmed_up")} className="accent-emerald-500" /> Warmed up
          </label>
        </div>
      </div>
      <button
        onClick={() => onSubmit(form)}
        disabled={isPending}
        className="mt-4 bg-emerald-500 hover:bg-emerald-400 text-zinc-900 font-bold text-sm py-2 px-5 rounded transition-colors disabled:opacity-50"
      >
        {isPending ? "Saving..." : "Save Inbox"}
      </button>
    </div>
  );
}

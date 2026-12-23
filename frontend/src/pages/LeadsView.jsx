import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";

const STATUS_BADGE = {
  discovered:       "bg-indigo-500/20 text-indigo-400",
  scraping:         "bg-amber-500/20 text-amber-400",
  scraped:          "bg-amber-500/20 text-amber-400",
  auditing:         "bg-amber-500/20 text-amber-400",
  audited:          "bg-amber-500/20 text-amber-400",
  pending_review:   "bg-red-500/20 text-red-400",
  approved_in_queue:"bg-violet-500/20 text-violet-400",
  sent:             "bg-emerald-500/20 text-emerald-400",
  bounced:          "bg-red-500/20 text-red-400",
  blacklisted:      "bg-zinc-500/20 text-zinc-500",
  failed:           "bg-red-500/20 text-red-400",
};

const STATUS_FILTERS = [
  "all", "pending_review", "approved_in_queue", "sent", "audited", "failed", "blacklisted",
];

export default function LeadsView() {
  const [filterStatus, setFilterStatus] = useState("pending_review");
  const [selectedId, setSelectedId] = useState(null);
  const qc = useQueryClient();

  const { data: leads = [], isLoading } = useQuery({
    queryKey: ["leads", filterStatus],
    queryFn: () => api.getLeads(filterStatus === "all" ? undefined : filterStatus),
  });

  const selectedLead = leads.find((l) => l.id === selectedId);

  return (
    <div className="flex h-full">
      {/* Left panel - lead list */}
      <div className="w-80 flex-shrink-0 border-r border-zinc-800 flex flex-col">
        <div className="p-4 border-b border-zinc-800">
          <div className="text-sm font-bold text-zinc-100 mb-3">Lead Queue</div>
          <div className="flex flex-wrap gap-1">
            {STATUS_FILTERS.map((s) => (
              <button
                key={s}
                onClick={() => setFilterStatus(s)}
                className={`text-xs px-2 py-1 rounded transition-colors ${
                  filterStatus === s
                    ? "bg-emerald-500 text-zinc-900 font-bold"
                    : "bg-zinc-800 text-zinc-400 hover:text-zinc-100"
                }`}
              >
                {s.replace(/_/g, " ")}
              </button>
            ))}
          </div>
        </div>

        <div className="flex-1 overflow-auto">
          {isLoading ? (
            <div className="p-4 text-zinc-500 text-sm">Loading...</div>
          ) : leads.length === 0 ? (
            <div className="p-4 text-zinc-600 text-sm">No leads in this category</div>
          ) : (
            leads.map((lead) => (
              <button
                key={lead.id}
                onClick={() => setSelectedId(lead.id)}
                className={`w-full text-left p-4 border-b border-zinc-800/50 hover:bg-zinc-800/40 transition-colors ${
                  selectedId === lead.id ? "bg-zinc-800/60 border-l-2 border-l-emerald-500" : ""
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-sm text-zinc-100 truncate">
                      {lead.company_name || lead.target_url}
                    </div>
                    <div className="text-xs text-zinc-500 truncate mt-0.5">{lead.target_url}</div>
                  </div>
                  <span className={`text-xs px-1.5 py-0.5 rounded flex-shrink-0 ${STATUS_BADGE[lead.status] || "bg-zinc-700 text-zinc-400"}`}>
                    {lead.status.replace(/_/g, " ")}
                  </span>
                </div>
                {lead.pitch_subject && (
                  <div className="text-xs text-zinc-600 mt-1.5 truncate">
                    ✉ {lead.pitch_subject}
                  </div>
                )}
              </button>
            ))
          )}
        </div>
      </div>

      {/* Right panel - review/edit */}
      <div className="flex-1 overflow-auto">
        {selectedLead ? (
          <LeadReviewPanel
            lead={selectedLead}
            onAction={() => {
              qc.invalidateQueries(["leads"]);
              setSelectedId(null);
            }}
          />
        ) : (
          <div className="h-full flex items-center justify-center text-zinc-700">
            <div className="text-center">
              <div className="text-4xl mb-3">◈</div>
              <div className="text-sm">Select a lead to review</div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────
// REVIEW PANEL
// ─────────────────────────────────────────────

function LeadReviewPanel({ lead, onAction }) {
  const [email, setEmail] = useState(lead.contact_email || "");
  const [subject, setSubject] = useState(lead.pitch_subject || "");
  const [body, setBody] = useState(lead.pitch_body || "");
  const [error, setError] = useState("");
  const qc = useQueryClient();

  const approveMutation = useMutation({
    mutationFn: () => {
      if (!email) throw new Error("Contact email is required");
      return api.approveLead(lead.id, {
        contact_email: email,
        pitch_subject: subject,
        pitch_body: body,
      });
    },
    onSuccess: () => { setError(""); onAction(); },
    onError: (e) => setError(e.message),
  });

  const regenMutation = useMutation({
    mutationFn: () => api.regeneratePitch(lead.id),
    onSuccess: () => { qc.invalidateQueries(["leads"]); },
  });

  const blacklistMutation = useMutation({
    mutationFn: () => api.blacklistLead(lead.id),
    onSuccess: onAction,
  });

  const audit = lead.full_audit;

  return (
    <div className="p-6 max-w-3xl mx-auto space-y-6">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          <h2 className="text-xl font-bold text-zinc-100">
            {lead.company_name || "Unknown Company"}
          </h2>
          <a
            href={lead.target_url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sm text-emerald-400 hover:underline"
          >
            {lead.target_url} ↗
          </a>
        </div>
        <span className={`text-xs px-2 py-1 rounded ${STATUS_BADGE[lead.status] || ""}`}>
          {lead.status.replace(/_/g, " ")}
        </span>
      </div>

      {/* Audit scores */}
      {audit?.audit_score && (
        <div className="grid grid-cols-3 gap-3">
          {[
            ["Technical", audit.audit_score.technical],
            ["Conversion", audit.audit_score.conversion],
            ["Mobile", audit.audit_score.mobile],
          ].map(([label, score]) => (
            <div key={label} className="bg-zinc-900 border border-zinc-800 rounded-lg p-3">
              <div className="text-xs text-zinc-500 mb-1">{label}</div>
              <div className={`text-2xl font-bold ${score < 40 ? "text-red-400" : score < 70 ? "text-amber-400" : "text-emerald-400"}`}>
                {score}
              </div>
              <div className="text-xs text-zinc-600">/100</div>
            </div>
          ))}
        </div>
      )}

      {/* Vision bugs */}
      {lead.vision_bugs?.length > 0 && (
        <div className="bg-zinc-900 border border-red-900/40 rounded-lg p-4">
          <div className="text-xs font-bold text-red-400 uppercase tracking-wider mb-3">
            ⚠ Critical Issues Found
          </div>
          <ul className="space-y-2">
            {lead.vision_bugs.map((bug, i) => (
              <li key={i} className="text-sm text-zinc-300 flex gap-2">
                <span className="text-red-500 flex-shrink-0">{i + 1}.</span>
                <span>{bug}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Contact email */}
      <div>
        <label className="block text-xs text-zinc-500 mb-1.5 uppercase tracking-wider">
          Target Contact Email *
        </label>
        <input
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="owner@targetbiz.com"
          className="w-full bg-zinc-900 border border-zinc-700 rounded px-3 py-2 text-sm text-zinc-100 focus:outline-none focus:border-emerald-500"
        />
      </div>

      {/* Email subject */}
      <div>
        <label className="block text-xs text-zinc-500 mb-1.5 uppercase tracking-wider">
          Email Subject
        </label>
        <input
          type="text"
          value={subject}
          onChange={(e) => setSubject(e.target.value)}
          className="w-full bg-zinc-900 border border-zinc-700 rounded px-3 py-2 text-sm text-zinc-100 focus:outline-none focus:border-emerald-500"
        />
      </div>

      {/* Email body */}
      <div>
        <div className="flex items-center justify-between mb-1.5">
          <label className="text-xs text-zinc-500 uppercase tracking-wider">
            Email Body
          </label>
          <span className="text-xs text-zinc-600">
            {body.split(" ").filter(Boolean).length} words
            {lead.pitch_version > 1 && ` · v${lead.pitch_version}`}
          </span>
        </div>
        <textarea
          value={body}
          onChange={(e) => setBody(e.target.value)}
          rows={12}
          className="w-full bg-zinc-900 border border-zinc-700 rounded px-3 py-2 text-sm text-zinc-300 font-mono focus:outline-none focus:border-emerald-500 resize-none"
        />
      </div>

      {/* Error */}
      {error && (
        <div className="text-sm text-red-400 bg-red-500/10 border border-red-900/50 rounded px-3 py-2">
          {error}
        </div>
      )}

      {/* Actions */}
      <div className="flex gap-3 pt-2">
        <button
          onClick={() => approveMutation.mutate()}
          disabled={approveMutation.isPending}
          className="flex-1 bg-emerald-500 hover:bg-emerald-400 text-zinc-900 font-bold text-sm py-2.5 px-4 rounded transition-colors disabled:opacity-50"
        >
          {approveMutation.isPending ? "Queuing..." : "✓ Approve & Queue to Send"}
        </button>

        <button
          onClick={() => regenMutation.mutate()}
          disabled={regenMutation.isPending}
          className="bg-zinc-800 hover:bg-zinc-700 text-zinc-200 text-sm py-2.5 px-4 rounded transition-colors disabled:opacity-50 border border-zinc-700"
        >
          {regenMutation.isPending ? "..." : "⟳ Regenerate"}
        </button>

        <button
          onClick={() => {
            if (confirm("Blacklist this lead? It won't be contacted again.")) {
              blacklistMutation.mutate();
            }
          }}
          disabled={blacklistMutation.isPending}
          className="bg-red-500/10 hover:bg-red-500/20 text-red-400 text-sm py-2.5 px-4 rounded transition-colors border border-red-900/40"
        >
          ✕ Blacklist
        </button>
      </div>
    </div>
  );
}

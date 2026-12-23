import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";

const STATUS_COLORS = {
  discovered: "#6366f1", scraping: "#f59e0b", scraped: "#f59e0b",
  auditing: "#f59e0b", audited: "#f59e0b", pending_review: "#ef4444",
  approved_in_queue: "#8b5cf6", sent: "#22c55e", bounced: "#ef4444",
  blacklisted: "#71717a", failed: "#dc2626",
};

export default function StatsView() {
  const { data: stats, isLoading } = useQuery({
    queryKey: ["stats"],
    queryFn: api.getStats,
    refetchInterval: 10_000,
  });

  if (isLoading) return <div className="p-8 text-zinc-500 text-sm">Loading...</div>;

  const byStatus = stats?.by_status || {};
  const total = stats?.total_leads || 0;

  const bigStats = [
    { label: "Total Leads", value: total, color: "text-zinc-100" },
    { label: "Pending Review", value: byStatus.pending_review || 0, color: "text-red-400" },
    { label: "Sent Today", value: stats?.emails_sent_today || 0, color: "text-emerald-400" },
    { label: "Inbox Capacity", value: stats?.inbox_capacity_remaining || 0, color: "text-violet-400" },
    { label: "Reply Rate", value: `${stats?.reply_rate || 0}%`, color: "text-amber-400" },
    { label: "Total Sent", value: byStatus.sent || 0, color: "text-emerald-400" },
  ];

  const pipelineStages = [
    ["discovered", "Discovered"],
    ["scraping", "Scraping"],
    ["audited", "Audited"],
    ["pending_review", "Pending Review"],
    ["approved_in_queue", "Queued"],
    ["sent", "Sent"],
    ["failed", "Failed"],
    ["blacklisted", "Blacklisted"],
  ];

  return (
    <div className="p-8 max-w-4xl mx-auto space-y-8">
      <div>
        <h2 className="text-xl font-bold text-zinc-100">Analytics</h2>
        <p className="text-sm text-zinc-500 mt-0.5">Real-time pipeline metrics</p>
      </div>

      {/* Big stats */}
      <div className="grid grid-cols-3 gap-4">
        {bigStats.map(({ label, value, color }) => (
          <div key={label} className="bg-zinc-900 border border-zinc-800 rounded-xl p-5">
            <div className="text-xs text-zinc-500 mb-2 uppercase tracking-wider">{label}</div>
            <div className={`text-3xl font-bold ${color}`}>{value}</div>
          </div>
        ))}
      </div>

      {/* Pipeline funnel */}
      <div className="bg-zinc-900 border border-zinc-800 rounded-xl p-6">
        <div className="text-sm font-bold text-zinc-300 mb-5">Pipeline Funnel</div>
        <div className="space-y-3">
          {pipelineStages.map(([key, label]) => {
            const count = byStatus[key] || 0;
            const pct = total > 0 ? (count / total) * 100 : 0;
            const color = STATUS_COLORS[key] || "#52525b";
            return (
              <div key={key}>
                <div className="flex justify-between text-xs mb-1.5">
                  <span className="text-zinc-400">{label}</span>
                  <span className="text-zinc-300 font-bold">{count}</span>
                </div>
                <div className="h-2 bg-zinc-800 rounded-full overflow-hidden">
                  <div
                    className="h-full rounded-full transition-all duration-500"
                    style={{ width: `${Math.max(pct, count > 0 ? 1 : 0)}%`, backgroundColor: color }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Conversion calc */}
      <div className="bg-zinc-900 border border-zinc-800 rounded-xl p-6">
        <div className="text-sm font-bold text-zinc-300 mb-4">Conversion Pipeline</div>
        <div className="grid grid-cols-4 gap-4 text-center">
          {[
            ["Audited", byStatus.audited || 0, "→"],
            ["Sent", byStatus.sent || 0, "→"],
            ["Replied", Math.round((byStatus.sent || 0) * (stats?.reply_rate || 0) / 100), "→"],
            ["Projected Clients", Math.max(1, Math.round((byStatus.sent || 0) * (stats?.reply_rate || 0) / 100 * 0.3)), ""],
          ].map(([label, value, arrow]) => (
            <div key={label} className="flex items-center gap-2">
              <div className="flex-1">
                <div className="text-2xl font-bold text-zinc-100">{value}</div>
                <div className="text-xs text-zinc-500 mt-1">{label}</div>
              </div>
              {arrow && <div className="text-zinc-700 text-lg">{arrow}</div>}
            </div>
          ))}
        </div>
        <p className="text-xs text-zinc-600 mt-4">
          Projected clients assumes 30% close rate on replies. Typical cold email reply rate: 2–8%.
        </p>
      </div>
    </div>
  );
}

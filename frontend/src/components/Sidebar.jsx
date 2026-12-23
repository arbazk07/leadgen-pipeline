import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";

const NAV = [
  { id: "leads", icon: "◈", label: "Lead Queue" },
  { id: "pipeline", icon: "⟳", label: "Pipeline" },
  { id: "credentials", icon: "✉", label: "Inboxes" },
  { id: "stats", icon: "▲", label: "Analytics" },
];

const STATUS_COLORS = {
  discovered: "#6366f1",
  scraping: "#f59e0b",
  scraped: "#f59e0b",
  auditing: "#f59e0b",
  audited: "#f59e0b",
  pending_review: "#ef4444",
  approved_in_queue: "#8b5cf6",
  sent: "#22c55e",
  bounced: "#ef4444",
  blacklisted: "#71717a",
  failed: "#ef4444",
};

export default function Sidebar({ activeView, setActiveView }) {
  const { data: stats } = useQuery({ queryKey: ["stats"], queryFn: api.getStats });

  const pendingCount = stats?.by_status?.pending_review ?? 0;

  return (
    <aside className="w-56 flex-shrink-0 bg-zinc-900 border-r border-zinc-800 flex flex-col">
      {/* Logo */}
      <div className="p-4 border-b border-zinc-800">
        <div className="text-sm font-bold text-emerald-400 tracking-widest">LEADGEN</div>
        <div className="text-xs text-zinc-500 mt-0.5">pipeline v1.0</div>
      </div>

      {/* Nav */}
      <nav className="flex-1 p-3 space-y-1">
        {NAV.map((item) => (
          <button
            key={item.id}
            onClick={() => setActiveView(item.id)}
            className={`w-full flex items-center gap-3 px-3 py-2 rounded text-sm transition-colors text-left ${
              activeView === item.id
                ? "bg-emerald-500/10 text-emerald-400"
                : "text-zinc-400 hover:text-zinc-100 hover:bg-zinc-800"
            }`}
          >
            <span className="w-4 text-center">{item.icon}</span>
            <span>{item.label}</span>
            {item.id === "leads" && pendingCount > 0 && (
              <span className="ml-auto bg-red-500 text-white text-xs px-1.5 py-0.5 rounded-full">
                {pendingCount}
              </span>
            )}
          </button>
        ))}
      </nav>

      {/* Stats mini */}
      {stats && (
        <div className="p-3 border-t border-zinc-800 space-y-2">
          <div className="text-xs text-zinc-500 uppercase tracking-wider mb-2">Today</div>
          <div className="flex justify-between text-xs">
            <span className="text-zinc-400">Sent</span>
            <span className="text-emerald-400">{stats.emails_sent_today}</span>
          </div>
          <div className="flex justify-between text-xs">
            <span className="text-zinc-400">Capacity</span>
            <span className="text-zinc-200">{stats.inbox_capacity_remaining}</span>
          </div>
          <div className="flex justify-between text-xs">
            <span className="text-zinc-400">Reply rate</span>
            <span className="text-zinc-200">{stats.reply_rate}%</span>
          </div>
        </div>
      )}
    </aside>
  );
}

import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import Sidebar from "./components/Sidebar";
import LeadsView from "./pages/LeadsView";
import PipelineView from "./pages/PipelineView";
import CredentialsView from "./pages/CredentialsView";
import StatsView from "./pages/StatsView";

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 15_000, refetchInterval: 30_000 } },
});

export default function App() {
  const [activeView, setActiveView] = useState("leads");

  const views = {
    leads: <LeadsView />,
    pipeline: <PipelineView />,
    credentials: <CredentialsView />,
    stats: <StatsView />,
  };

  return (
    <QueryClientProvider client={queryClient}>
      <div className="flex h-screen bg-zinc-950 text-zinc-100 font-mono overflow-hidden">
        <Sidebar activeView={activeView} setActiveView={setActiveView} />
        <main className="flex-1 overflow-auto">
          {views[activeView] || views.leads}
        </main>
      </div>
    </QueryClientProvider>
  );
}

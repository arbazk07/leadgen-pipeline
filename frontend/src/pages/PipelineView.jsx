import { useState, useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";

export default function PipelineView() {
  const [urlInput, setUrlInput] = useState("");
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const fileRef = useRef(null);
  const qc = useQueryClient();

  const importMutation = useMutation({
    mutationFn: (urls) => api.importUrls(urls, true),
    onSuccess: (data) => {
      setResult(data);
      setUrlInput("");
      qc.invalidateQueries(["leads"]);
      qc.invalidateQueries(["stats"]);
    },
    onError: (e) => setError(e.message),
  });

  const csvMutation = useMutation({
    mutationFn: (formData) => api.importCsv(formData),
    onSuccess: (data) => {
      setResult(data);
      qc.invalidateQueries(["leads"]);
    },
    onError: (e) => setError(e.message),
  });

  const handleUrlImport = () => {
    const urls = urlInput
      .split("\n")
      .map((u) => u.trim())
      .filter(Boolean);
    if (!urls.length) return setError("Enter at least one URL");
    setError("");
    importMutation.mutate(urls);
  };

  const handleCsvUpload = (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("url_column", "url");
    fd.append("run_pipeline", "true");
    csvMutation.mutate(fd);
  };

  const isPending = importMutation.isPending || csvMutation.isPending;

  return (
    <div className="p-8 max-w-2xl mx-auto space-y-8">
      <div>
        <h2 className="text-xl font-bold text-zinc-100 mb-1">Pipeline Control</h2>
        <p className="text-sm text-zinc-500">
          Import target URLs. The pipeline will automatically scrape, audit, and generate pitches.
        </p>
      </div>

      {/* URL paste import */}
      <div className="bg-zinc-900 border border-zinc-800 rounded-xl p-6 space-y-4">
        <div className="text-sm font-bold text-zinc-300">Paste URLs</div>
        <textarea
          value={urlInput}
          onChange={(e) => setUrlInput(e.target.value)}
          placeholder={"https://example-client.com\nhttps://another-biz.com\n..."}
          rows={8}
          className="w-full bg-zinc-950 border border-zinc-700 rounded px-3 py-2 text-sm text-zinc-300 font-mono focus:outline-none focus:border-emerald-500 resize-none"
        />
        <div className="flex items-center gap-3">
          <button
            onClick={handleUrlImport}
            disabled={isPending}
            className="bg-emerald-500 hover:bg-emerald-400 text-zinc-900 font-bold text-sm py-2 px-5 rounded transition-colors disabled:opacity-50"
          >
            {isPending ? "Processing..." : "⟳ Import & Run Pipeline"}
          </button>
          <span className="text-xs text-zinc-600">
            {urlInput.split("\n").filter((l) => l.trim()).length} URLs
          </span>
        </div>
      </div>

      {/* CSV upload */}
      <div className="bg-zinc-900 border border-zinc-800 rounded-xl p-6 space-y-4">
        <div className="text-sm font-bold text-zinc-300">Upload CSV</div>
        <p className="text-xs text-zinc-500">
          CSV must have a column named <code className="text-zinc-300">url</code>. 
          Other columns (company_name, contact_email) are imported if present.
        </p>
        <input
          ref={fileRef}
          type="file"
          accept=".csv"
          onChange={handleCsvUpload}
          className="hidden"
        />
        <button
          onClick={() => fileRef.current?.click()}
          disabled={isPending}
          className="bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 text-zinc-200 text-sm py-2 px-5 rounded transition-colors disabled:opacity-50"
        >
          ↑ Choose CSV File
        </button>
      </div>

      {/* Error */}
      {error && (
        <div className="text-sm text-red-400 bg-red-500/10 border border-red-900/50 rounded px-4 py-3">
          {error}
        </div>
      )}

      {/* Success result */}
      {result && (
        <div className="bg-emerald-500/10 border border-emerald-900/50 rounded-xl p-5">
          <div className="text-sm font-bold text-emerald-400 mb-2">
            ✓ Pipeline Started
          </div>
          <div className="text-sm text-zinc-300 space-y-1">
            <div>Imported: <span className="text-zinc-100 font-bold">{result.imported}</span> leads</div>
            <div>Pipeline: <span className="text-zinc-100">{result.pipeline}</span></div>
          </div>
          <p className="text-xs text-zinc-500 mt-3">
            Leads will appear in the review queue as audits complete. Processing takes 30–90s per lead.
          </p>
        </div>
      )}

      {/* Pipeline flow diagram */}
      <div className="bg-zinc-900 border border-zinc-800 rounded-xl p-6">
        <div className="text-xs font-bold text-zinc-500 uppercase tracking-wider mb-4">Pipeline Flow</div>
        <div className="flex items-center gap-2 flex-wrap text-xs">
          {[
            ["URL", "indigo"],
            ["Scrape", "amber"],
            ["Vision AI", "amber"],
            ["Reasoning AI", "amber"],
            ["Review", "red"],
            ["Send", "emerald"],
          ].map(([label, color], i, arr) => (
            <div key={label} className="flex items-center gap-2">
              <div className={`px-2 py-1 rounded bg-${color}-500/20 text-${color}-400 font-bold`}>
                {label}
              </div>
              {i < arr.length - 1 && <span className="text-zinc-700">→</span>}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

import { useEffect, useState } from "react";
import { getChannels, runAutomationBatch } from "../services/api";

export default function Automation() {
  const [channels, setChannels] = useState(null);
  const [msg, setMsg] = useState("");
  const [limit, setLimit] = useState(20);

  useEffect(() => {
    getChannels().then(setChannels).catch(() => {});
  }, []);

  const run = async () => {
    try {
      const r = await runAutomationBatch(Number(limit));
      setMsg(`Queued task ${r.task_id}`);
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  return (
    <div className="space-y-4 max-w-lg">
      <h2 className="text-xl font-semibold">Automation</h2>
      {channels && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm space-y-1">
          <p>Source: {channels.source ?? "not set"}</p>
          <p>Processing: {channels.processing ?? "not set"}</p>
          <p>Final: {channels.final ?? "not set"}</p>
        </div>
      )}
      <div className="flex items-center gap-2">
        <input
          type="number"
          className="w-24 rounded-lg bg-slate-900 border border-slate-700 px-3 py-2 text-sm"
          value={limit}
          onChange={(e) => setLimit(e.target.value)}
        />
        <button
          onClick={run}
          className="rounded-lg bg-brand-600 hover:bg-brand-700 px-4 py-2 text-sm font-medium"
        >
          Run Batch
        </button>
      </div>
      {msg && <p className="text-sm text-slate-300">{msg}</p>}
    </div>
  );
}

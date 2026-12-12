import { useEffect, useState } from "react";
import { getStats } from "../services/api";

function StatCard({ label, value }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <p className="text-xs uppercase tracking-wide text-slate-400">{label}</p>
      <p className="mt-1 text-2xl font-semibold text-white">{value ?? "—"}</p>
    </div>
  );
}

export default function Overview() {
  const [stats, setStats] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    getStats()
      .then(setStats)
      .catch((e) => setError(e.message || "Failed to load stats"));
  }, []);

  if (error) {
    return (
      <div className="text-red-400">
        Failed to load: {error}. Is the API running?
      </div>
    );
  }

  if (!stats) return <div className="text-slate-400">Loading…</div>;

  return (
    <div>
      <h2 className="text-xl font-semibold mb-4">Overview</h2>
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 gap-3">
        <StatCard label="Total Users" value={stats.total_users} />
        <StatCard label="Active Subscriptions" value={stats.active_subscriptions} />
        <StatCard label="Free Users" value={stats.free_users} />
        <StatCard label="Revenue (₹)" value={stats.revenue_recorded} />
        <StatCard label="Pending Payments" value={stats.pending_payments} />
        <StatCard label="Approved Payments" value={stats.approved_payments} />
        <StatCard label="Source Posts" value={stats.total_source_posts} />
        <StatCard label="Successful Jobs" value={stats.successful_processing_jobs} />
        <StatCard label="Failed Jobs" value={stats.failed_jobs} />
        <StatCard label="Generated Links" value={stats.total_generated_links} />
        <StatCard label="Deliveries" value={stats.total_delivered_media_files} />
      </div>
    </div>
  );
}

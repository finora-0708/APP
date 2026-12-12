import { useEffect, useState } from "react";
import {
  getPendingPayments,
  approvePayment,
  rejectPayment,
} from "../services/api";

export default function Payments() {
  const [items, setItems] = useState([]);
  const [adminId, setAdminId] = useState("");
  const [msg, setMsg] = useState("");

  const load = () =>
    getPendingPayments()
      .then(setItems)
      .catch((e) => setMsg(e.message));

  useEffect(() => {
    load();
  }, []);

  const act = async (id, action) => {
    if (!adminId) {
      setMsg("Enter your admin Telegram ID first");
      return;
    }
    try {
      if (action === "approve") {
        await approvePayment(id, Number(adminId));
      } else {
        await rejectPayment(id, Number(adminId));
      }
      setMsg(`Payment ${id} ${action}d`);
      load();
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  return (
    <div className="space-y-4">
      <h2 className="text-xl font-semibold">Pending Payments</h2>
      <input
        className="rounded-lg bg-slate-900 border border-slate-700 px-3 py-2 text-sm"
        placeholder="Your admin Telegram ID"
        value={adminId}
        onChange={(e) => setAdminId(e.target.value)}
      />
      <div className="space-y-2">
        {items.length === 0 && (
          <p className="text-slate-400 text-sm">No pending payments.</p>
        )}
        {items.map((p) => (
          <div
            key={p.id}
            className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 flex flex-wrap items-center justify-between gap-3"
          >
            <div className="text-sm">
              <p className="font-medium text-white">
                #{p.id} — ₹{p.amount}
              </p>
              <p className="text-slate-400">
                User {p.user_telegram_id} @{p.username || "—"} · UTR{" "}
                {p.utr_number}
              </p>
            </div>
            <div className="flex gap-2">
              <button
                onClick={() => act(p.id, "approve")}
                className="rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-sm"
              >
                Approve
              </button>
              <button
                onClick={() => act(p.id, "reject")}
                className="rounded-lg bg-red-600/80 hover:bg-red-600 px-3 py-1.5 text-sm"
              >
                Reject
              </button>
            </div>
          </div>
        ))}
      </div>
      {msg && <p className="text-sm text-slate-300">{msg}</p>}
    </div>
  );
}

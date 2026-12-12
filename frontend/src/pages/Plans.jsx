import { useEffect, useState } from "react";
import { getPlans } from "../services/api";

export default function Plans() {
  const [plans, setPlans] = useState([]);

  useEffect(() => {
    getPlans().then(setPlans).catch(() => {});
  }, []);

  return (
    <div className="space-y-4">
      <h2 className="text-xl font-semibold">Subscription Plans</h2>
      <div className="grid md:grid-cols-3 gap-3">
        {plans.map((p) => (
          <div
            key={p.id}
            className="rounded-xl border border-slate-800 bg-slate-900/60 p-4"
          >
            <h3 className="font-semibold text-white">{p.name}</h3>
            <p className="text-2xl mt-1">
              ₹{p.price}
              <span className="text-sm text-slate-400">
                {" "}
                / {p.duration_days}d
              </span>
            </p>
            <p className="text-sm text-slate-400 mt-2">
              {p.unlimited ? "Unlimited" : `${p.usage_limit} downloads`}
            </p>
            <p className="text-sm text-slate-500 mt-1">{p.description}</p>
          </div>
        ))}
        {plans.length === 0 && (
          <p className="text-slate-400 text-sm">
            No plans yet. Seed defaults on first API boot or create via admin.
          </p>
        )}
      </div>
    </div>
  );
}

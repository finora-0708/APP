import { useEffect, useState } from "react";
import { botApi } from "../services/api";

const inp = "w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white";
const btn = "rounded-lg bg-sky-600 hover:bg-sky-500 px-3 py-2 text-sm text-white disabled:opacity-50";
const card = "rounded-xl border border-slate-800 bg-slate-900/60 p-4";
const err = (e) => e?.response?.data?.detail || "Something went wrong";

function Settings() {
  const [data, setData] = useState(null);
  const [msg, setMsg] = useState("");
  useEffect(() => { botApi.getConfig().then(setData); }, []);
  if (!data) return <p className="text-slate-400">Loading...</p>;
  const set = (k, v) => setData({ ...data, values: { ...data.values, [k]: v } });
  const save = async () => {
    try { await botApi.saveConfig(data.values); setMsg("Saved. The bot uses it immediately."); }
    catch (e) { setMsg(err(e)); }
  };
  return (
    <div className={card + " space-y-3 max-w-xl"}>
      {Object.entries(data.fields).map(([k, f]) => (
        <label key={k} className="block text-sm">
          <span className="text-slate-300">{f.label}</span>
          {f.type === "bool" ? (
            <input type="checkbox" className="ml-3" checked={!!data.values[k]} onChange={(e) => set(k, e.target.checked)} />
          ) : (
            <input className={inp + " mt-1"} type={f.type === "int" ? "number" : "text"}
              value={data.values[k] ?? ""} onChange={(e) => set(k, e.target.value)} />
          )}
        </label>
      ))}
      <button className={btn} onClick={save}>Save</button>
      {msg && <p className="text-sm text-emerald-400">{msg}</p>}
    </div>
  );
}

function PlanForm({ plan, onDone }) {
  const [f, setF] = useState(plan);
  const [e, setE] = useState("");
  const body = { ...f, price: Number(f.price), duration_days: Number(f.duration_days), sort_order: Number(f.sort_order || 0) };
  const save = async () => {
    try { f.id ? await botApi.updatePlan(f.id, body) : await botApi.createPlan(body); onDone(); }
    catch (x) { setE(err(x)); }
  };
  const del = async () => { if (confirm("Delete this plan?")) { await botApi.deletePlan(f.id); onDone(); } };
  return (
    <div className={card + " space-y-2"}>
      <input className={inp} placeholder="Name" value={f.name} onChange={(x) => setF({ ...f, name: x.target.value })} />
      <div className="flex gap-2">
        <input className={inp} type="number" placeholder="Price Rs" value={f.price} onChange={(x) => setF({ ...f, price: x.target.value })} />
        <input className={inp} type="number" placeholder="Days" value={f.duration_days} onChange={(x) => setF({ ...f, duration_days: x.target.value })} />
        <input className={inp} type="number" placeholder="Order" value={f.sort_order} onChange={(x) => setF({ ...f, sort_order: x.target.value })} />
      </div>
      <textarea className={inp} rows={4} placeholder="Benefits, one per line" value={f.benefits}
        onChange={(x) => setF({ ...f, benefits: x.target.value })} />
      <label className="text-sm text-slate-300">
        <input type="checkbox" checked={f.is_active} onChange={(x) => setF({ ...f, is_active: x.target.checked })} /> Active (shown in bot)
      </label>
      <div className="flex gap-2">
        <button className={btn} onClick={save}>{f.id ? "Save" : "Add plan"}</button>
        {f.id && <button className="rounded-lg bg-red-700 px-3 py-2 text-sm text-white" onClick={del}>Delete</button>}
      </div>
      {e && <p className="text-sm text-red-400">{e}</p>}
    </div>
  );
}

function Plans() {
  const [plans, setPlans] = useState([]);
  const load = () => botApi.getPlans().then(setPlans);
  useEffect(() => { load(); }, []);
  const blank = { name: "", price: "", duration_days: "", benefits: "", is_active: true, sort_order: plans.length + 1 };
  return (
    <div className="grid md:grid-cols-3 gap-3">
      {plans.map((p) => <PlanForm key={p.id + "-" + p.price + p.name} plan={p} onDone={load} />)}
      <PlanForm key={"new" + plans.length} plan={blank} onDone={load} />
    </div>
  );
}

function Users() {
  const [q, setQ] = useState("");
  const [d, setD] = useState({ total: 0, users: [] });
  const load = () => botApi.getUsers(q).then(setD);
  useEffect(() => { load(); }, []);
  const upd = async (u, b) => { await botApi.updateUser(u.id, b); load(); };
  return (
    <div className="space-y-3">
      <div className="flex gap-2 items-center">
        <input className={inp + " max-w-xs"} placeholder="Search name, @username or ID" value={q}
          onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && load()} />
        <button className={btn} onClick={load}>Search</button>
        <span className="text-sm text-slate-400">Total users: {d.total}</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm text-left">
          <thead className="text-slate-400">
            <tr><th className="p-2">User</th><th>Telegram ID</th><th>Credits</th><th>Plan</th><th>Invited</th><th>Joined</th><th></th></tr>
          </thead>
          <tbody>
            {d.users.map((u) => (
              <tr key={u.id} className="border-t border-slate-800">
                <td className="p-2">{u.name || "-"} {u.username && <span className="text-slate-400">@{u.username}</span>}</td>
                <td>{u.telegram_id}</td>
                <td>
                  <button className="text-sky-400 mr-2" title="Edit credits"
                    onClick={() => { const v = prompt("New credits", u.credits); if (v !== null && v !== "") upd(u, { credits: Number(v) }); }}>
                    {u.credits}
                  </button>
                </td>
                <td>{u.plan || "-"}</td>
                <td>{u.referrals}</td>
                <td>{u.joined ? new Date(u.joined).toLocaleDateString() : "-"}</td>
                <td>
                  <button className={u.blocked ? "text-emerald-400" : "text-red-400"} onClick={() => upd(u, { blocked: !u.blocked })}>
                    {u.blocked ? "Unblock" : "Block"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Messages() {
  const [m, setM] = useState(null);
  const [saved, setSaved] = useState("");
  const load = () => botApi.getMessages().then(setM);
  useEffect(() => { load(); }, []);
  if (!m) return <p className="text-slate-400">Loading...</p>;
  const edit = (k, t) => setM({ ...m, [k]: { ...m[k], text: t } });
  const save = async (k, text) => { await botApi.saveMessage(k, text); setSaved(k); load(); };
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-400">HTML tags like &lt;b&gt; work. Keep the {"{variables}"} shown under each box. The bot applies small caps automatically.</p>
      {Object.entries(m).map(([k, v]) => (
        <div key={k} className={card + " space-y-2"}>
          <div className="flex justify-between text-sm">
            <b className="text-white">{v.title} {v.custom && <span className="text-amber-400">(customised)</span>}</b>
            {saved === k && <span className="text-emerald-400">Saved</span>}
          </div>
          <textarea className={inp} rows={5} value={v.text} onChange={(e) => edit(k, e.target.value)} />
          <div className="flex gap-2 items-center">
            <button className={btn} onClick={() => save(k, v.text)}>Save</button>
            <button className="text-sm text-slate-300 underline" onClick={() => save(k, "")}>Restore default</button>
            {v.variables && <span className="text-xs text-slate-500">Variables: {v.variables}</span>}
          </div>
        </div>
      ))}
    </div>
  );
}

const TABS = { Settings, Users, Plans, Messages };

export default function BotSettings() {
  const [tab, setTab] = useState("Settings");
  const Tab = TABS[tab];
  return (
    <div className="space-y-4">
      <h2 className="text-xl font-semibold">Bot Settings</h2>
      <div className="flex gap-2">
        {Object.keys(TABS).map((t) => (
          <button key={t} onClick={() => setTab(t)}
            className={"rounded-lg px-3 py-1.5 text-sm " + (tab === t ? "bg-sky-600 text-white" : "bg-slate-800 text-slate-300")}>
            {t === "Settings" ? "UPI & Settings" : t}
          </button>
        ))}
      </div>
      <Tab />
    </div>
  );
}

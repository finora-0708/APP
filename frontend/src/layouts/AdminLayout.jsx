import { NavLink, Outlet } from "react-router-dom";

const nav = [
  { to: "/", label: "Overview" },
  { to: "/telegram", label: "Telegram Account" },
  { to: "/automation", label: "Automation" },
  { to: "/payments", label: "Payments" },
  { to: "/bot", label: "Bot Settings" },
  { to: "/plans", label: "Plans" },
  { to: "/system", label: "System" },
];

export default function AdminLayout() {
  return (
    <div className="min-h-screen flex bg-slate-950">
      <aside className="w-60 border-r border-slate-800 bg-slate-900/80 p-4 flex flex-col gap-1">
        <div className="mb-6 px-2">
          <h1 className="text-lg font-semibold text-white tracking-tight">
            TA Admin
          </h1>
          <p className="text-xs text-slate-400">Telegram Automation</p>
        </div>
        {nav.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.to === "/"}
            className={({ isActive }) =>
              `rounded-lg px-3 py-2 text-sm transition ${
                isActive
                  ? "bg-brand-600 text-white"
                  : "text-slate-300 hover:bg-slate-800"
              }`
            }
          >
            {item.label}
          </NavLink>
        ))}
      </aside>
      <main className="flex-1 p-6 overflow-auto">
        <Outlet />
      </main>
    </div>
  );
}

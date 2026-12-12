import { useEffect, useState } from "react";
import {
  getTelegramStatus,
  startLogin,
  submitOtp,
  submit2fa,
  disconnectTelegram,
} from "../services/api";

export default function TelegramAccount() {
  const [status, setStatus] = useState(null);
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [step, setStep] = useState("idle");
  const [msg, setMsg] = useState("");

  const refresh = () =>
    getTelegramStatus()
      .then(setStatus)
      .catch((e) => setMsg(e.message));

  useEffect(() => {
    refresh();
  }, []);

  const onStart = async () => {
    try {
      const r = await startLogin(phone);
      setMsg(r.message || "OTP sent");
      setStep("otp");
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  const onOtp = async () => {
    try {
      const r = await submitOtp(phone, code);
      if (r.status === "2fa_required") {
        setStep("2fa");
        setMsg("2FA password required");
      } else {
        setMsg("Connected");
        setStep("idle");
        refresh();
      }
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  const on2fa = async () => {
    try {
      await submit2fa(phone, password);
      setMsg("Connected");
      setStep("idle");
      refresh();
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  const onDisconnect = async () => {
    await disconnectTelegram();
    setMsg("Disconnected");
    refresh();
  };

  return (
    <div className="max-w-lg space-y-4">
      <h2 className="text-xl font-semibold">Telegram Account</h2>
      {status && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm space-y-1">
          <p>
            Status:{" "}
            <span className="font-medium text-white">{status.status}</span>
          </p>
          <p>Connected: {status.connected ? "Yes" : "No"}</p>
          <p>Phone: {status.phone || "—"}</p>
          <p>User: {status.username || status.first_name || "—"}</p>
          {status.last_error && (
            <p className="text-red-400">Error: {status.last_error}</p>
          )}
        </div>
      )}

      {step === "idle" && !status?.connected && (
        <div className="space-y-2">
          <input
            className="w-full rounded-lg bg-slate-900 border border-slate-700 px-3 py-2"
            placeholder="+91XXXXXXXXXX"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
          />
          <button
            onClick={onStart}
            className="rounded-lg bg-brand-600 hover:bg-brand-700 px-4 py-2 text-sm font-medium"
          >
            Request OTP
          </button>
        </div>
      )}

      {step === "otp" && (
        <div className="space-y-2">
          <input
            className="w-full rounded-lg bg-slate-900 border border-slate-700 px-3 py-2"
            placeholder="OTP code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
          <button
            onClick={onOtp}
            className="rounded-lg bg-brand-600 hover:bg-brand-700 px-4 py-2 text-sm font-medium"
          >
            Submit OTP
          </button>
        </div>
      )}

      {step === "2fa" && (
        <div className="space-y-2">
          <input
            type="password"
            className="w-full rounded-lg bg-slate-900 border border-slate-700 px-3 py-2"
            placeholder="2FA password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          <button
            onClick={on2fa}
            className="rounded-lg bg-brand-600 hover:bg-brand-700 px-4 py-2 text-sm font-medium"
          >
            Submit Password
          </button>
        </div>
      )}

      {status?.connected && (
        <button
          onClick={onDisconnect}
          className="rounded-lg bg-red-600/80 hover:bg-red-600 px-4 py-2 text-sm"
        >
          Disconnect
        </button>
      )}

      {msg && <p className="text-sm text-slate-300">{msg}</p>}
    </div>
  );
}

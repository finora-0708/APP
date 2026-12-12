import { useEffect, useState } from "react";
import {
  getChannels,
  getDialogs,
  saveChannels,
  runAutomationBatch,
  getBatchStatus,
} from "../services/api";

function ChannelSelect({ label, value, onChange, dialogs, loading }) {
  return (
    <div className="space-y-1">
      <label className="text-xs uppercase tracking-wide text-slate-400">
        {label}
      </label>
      <select
        className="w-full rounded-lg bg-slate-900 border border-slate-700 px-3 py-2 text-sm"
        value={value || ""}
        onChange={(e) => onChange(e.target.value)}
        disabled={loading}
      >
        <option value="">— Select channel —</option>
        {dialogs.map((d) => (
          <option key={d.id} value={String(d.id)}>
            {d.title}
            {d.username ? ` (@${d.username})` : ""} [{d.id}]
          </option>
        ))}
      </select>
    </div>
  );
}

export default function Automation() {
  const [configured, setConfigured] = useState(null);
  const [dialogs, setDialogs] = useState([]);
  const [source, setSource] = useState("");
  const [processing, setProcessing] = useState("");
  const [storage, setStorage] = useState("");
  const [finalCh, setFinalCh] = useState("");
  const [limit, setLimit] = useState(20);
  const [msg, setMsg] = useState("");
  const [loadingDialogs, setLoadingDialogs] = useState(false);

  const loadConfigured = () =>
    getChannels()
      .then((c) => {
        setConfigured(c);
        if (c.source?.telegram_id) setSource(String(c.source.telegram_id));
        if (c.processing?.telegram_id)
          setProcessing(String(c.processing.telegram_id));
        if (c.storage?.telegram_id) setStorage(String(c.storage.telegram_id));
        if (c.final?.telegram_id) setFinalCh(String(c.final.telegram_id));
      })
      .catch(() => {});

  useEffect(() => {
    loadConfigured();
  }, []);

  const loadDialogs = async () => {
    setLoadingDialogs(true);
    setMsg("");
    try {
      const r = await getDialogs();
      setDialogs(r.dialogs || []);
      setMsg(`Loaded ${r.count} channels/groups from connected account`);
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    } finally {
      setLoadingDialogs(false);
    }
  };

  const findMeta = (id) => dialogs.find((d) => String(d.id) === String(id));

  const onSave = async () => {
    if (!source || !processing || !storage || !finalCh) {
      setMsg("Select all four channels");
      return;
    }
    const s = findMeta(source);
    const p = findMeta(processing);
    const st = findMeta(storage);
    const f = findMeta(finalCh);
    try {
      await saveChannels({
        source_channel_id: Number(source),
        processing_channel_id: Number(processing),
        storage_channel_id: Number(storage),
        final_channel_id: Number(finalCh),
        source_title: s?.title,
        processing_title: p?.title,
        storage_title: st?.title,
        final_title: f?.title,
        source_username: s?.username,
        processing_username: p?.username,
        storage_username: st?.username,
        final_username: f?.username,
      });
      setMsg("Channels saved");
      loadConfigured();
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  const run = async () => {
    try {
      const r = await runAutomationBatch(Number(limit));
      setMsg("Batch started… status neeche update hoga");
      const t = setInterval(async () => {
        const st = await getBatchStatus().catch(() => null);
        if (st && !st.running) {
          clearInterval(t);
          setMsg("Batch finished: " + JSON.stringify(st.last));
        }
      }, 4000);
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  return (
    <div className="space-y-6 max-w-xl">
      <h2 className="text-xl font-semibold">Automation / Channels</h2>

      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
        <p className="text-sm text-slate-400">
          Connected Telegram account se channels load karo, phir{" "}
          <strong className="text-slate-200">Source → Processing → Storage → Final</strong>{" "}
          select karke Save karo.
        </p>
        <button
          onClick={loadDialogs}
          disabled={loadingDialogs}
          className="rounded-lg bg-slate-700 hover:bg-slate-600 px-4 py-2 text-sm font-medium"
        >
          {loadingDialogs ? "Loading…" : "Load channels from account"}
        </button>

        <ChannelSelect
          label="1. Source channel"
          value={source}
          onChange={setSource}
          dialogs={dialogs}
          loading={loadingDialogs}
        />
        <ChannelSelect
          label="2. Processing channel"
          value={processing}
          onChange={setProcessing}
          dialogs={dialogs}
          loading={loadingDialogs}
        />
        <ChannelSelect
          label="3. Storage channel (downloaded videos)"
          value={storage}
          onChange={setStorage}
          dialogs={dialogs}
          loading={loadingDialogs}
        />
        <ChannelSelect
          label="4. Final channel (image + new link)"
          value={finalCh}
          onChange={setFinalCh}
          dialogs={dialogs}
          loading={loadingDialogs}
        />

        <button
          onClick={onSave}
          className="rounded-lg bg-brand-600 hover:bg-brand-700 px-4 py-2 text-sm font-medium"
        >
          Save channel selection
        </button>
      </div>

      {configured && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm space-y-1">
          <p className="text-slate-400 text-xs uppercase mb-2">Saved</p>
          <p>
            Source:{" "}
            {configured.source
              ? `${configured.source.title || ""} (${configured.source.telegram_id})`
              : "—"}
          </p>
          <p>
            Processing:{" "}
            {configured.processing
              ? `${configured.processing.title || ""} (${configured.processing.telegram_id})`
              : "—"}
          </p>
          <p>
            Storage:{" "}
            {configured.storage
              ? `${configured.storage.title || ""} (${configured.storage.telegram_id})`
              : "—"}
          </p>
          <p>
            Final:{" "}
            {configured.final
              ? `${configured.final.title || ""} (${configured.final.telegram_id})`
              : "—"}
          </p>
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
          className="rounded-lg bg-emerald-600 hover:bg-emerald-500 px-4 py-2 text-sm font-medium"
        >
          Run Batch
        </button>
      </div>

      {msg && <p className="text-sm text-slate-300 whitespace-pre-wrap">{msg}</p>}
    </div>
  );
}

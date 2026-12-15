import { useEffect, useState } from "react";
import {
  getChannels,
  getDialogs,
  saveChannels,
  getBatchStatus,
  checkStorage,
  makeBotAdmin,
  watchStart,
  watchStop,
  getLinks,
  getForceJoin,
  addForceJoin,
  deleteForceJoin,
  forceJoinMakeAdmin,
} from "../services/api";

const STAGES = {
  starting: "Starting",
  making_bot_admin: "Making bot admin in channels",
  processing: "Reading source post",
  publishing_processing: "Posting in Processing channel",
  waiting_old_bot: "Waiting for old bot to send videos",
  downloading: "Downloading",
  uploading: "Uploading to Storage",
  handover_to_bot: "Giving videos to the delivery bot",
  publishing_final: "Posting in Final channel",
  post_done: "Post done",
  waiting_new_posts: "Waiting for new posts",
  finished: "Finished",
};
const fmtMB = (b) => ((b || 0) / 1048576).toFixed(1);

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
  const [extraSources, setExtraSources] = useState([]);
  const [processing, setProcessing] = useState("");
  const [storage, setStorage] = useState("");
  const [finalCh, setFinalCh] = useState("");
  const [joins, setJoins] = useState([]);
  const [joinLink, setJoinLink] = useState("");
  const [joinTitle, setJoinTitle] = useState("");
  const [joinId, setJoinId] = useState("");
  const [msg, setMsg] = useState("");
  const [loadingDialogs, setLoadingDialogs] = useState(false);
  const [batch, setBatch] = useState(null);
  const [links, setLinks] = useState([]);

  // live progress: poll while a batch runs (and once on page open)
  useEffect(() => {
    let stop = false;
    const tick = async () => {
      const st = await getBatchStatus().catch(() => null);
      if (!stop && st) setBatch(st);
    };
    const loadLinks = () =>
      getLinks().then((r) => !stop && setLinks(r.links || [])).catch(() => {});
    tick();
    loadLinks();
    const t = setInterval(tick, 2000);
    const t2 = setInterval(loadLinks, 10000);
    return () => {
      stop = true;
      clearInterval(t);
      clearInterval(t2);
    };
  }, []);

  const toggleWatch = async () => {
    try {
      if (batch?.watch?.enabled) await watchStop();
      else await watchStart();
      setMsg("");
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  const onMakeAdmin = async () => {
    try {
      const r = await makeBotAdmin();
      setMsg("Bot admin: " + Object.entries(r).map(([k, v]) => `${k}: ${v}`).join("\n"));
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };

  const onCheckStorage = async () => {
    const r = await checkStorage().catch((e) => ({
      ok: false,
      reason: e.response?.data?.detail || e.message,
    }));
    setMsg(r.ok ? `OK: bot @${r.bot} is ${r.status} in Storage channel` : `PROBLEM: ${r.reason}`);
  };

  const loadConfigured = () =>
    getChannels()
      .then((c) => {
        setConfigured(c);
        if (c.source?.telegram_id) setSource(String(c.source.telegram_id));
        setExtraSources((c.sources || []).slice(1).map((x) => String(x.telegram_id)));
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
        extra_sources: extraSources
          .filter((x) => x)
          .map((x) => ({ id: Number(x), title: findMeta(x)?.title, username: findMeta(x)?.username })),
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

  const loadJoins = () => getForceJoin().then(setJoins).catch(() => {});
  useEffect(() => {
    loadJoins();
  }, []);
  const addJoin = async () => {
    try {
      const r = await addForceJoin({ link: joinLink, title: joinTitle || null, chat_id: joinId || null });
      setJoinLink("");
      setJoinTitle("");
      setJoinId("");
      setMsg(
        !r.verifiable
          ? "Channel added, but its membership cannot be verified without a channel ID. The join button will still be shown."
          : r.bot_admin
          ? "Channel added. The bot is an admin there, so membership will be verified."
          : `Channel added, but the bot is NOT an admin there yet (${r.make_admin_result || r.bot_error || "unknown"}). Add the bot as admin, then press "Make bot admin".`
      );
      loadJoins();
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };
  const makeJoinAdmin = async () => {
    try {
      const r = await forceJoinMakeAdmin();
      setMsg(Object.entries(r.results).map(([k, v]) => `${k}: ${v}`).join("\n") || "No channels to update");
      loadJoins();
    } catch (e) {
      setMsg(e.response?.data?.detail || e.message);
    }
  };
  const removeJoin = async (id) => {
    await deleteForceJoin(id);
    loadJoins();
  };

  return (
    <div className="space-y-6 max-w-xl">
      <h2 className="text-xl font-semibold">Automation / Channels</h2>

      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
        <p className="text-sm text-slate-400">
          Load the channels from the connected Telegram account, then select{" "}
          <strong className="text-slate-200">Source → Processing → Storage → Final</strong>{" "}
          and save them.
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
        {extraSources.map((v, i) => (
          <div key={i} className="flex items-end gap-2">
            <div className="flex-1">
              <ChannelSelect
                label={`1.${i + 2} Another source channel`}
                value={v}
                onChange={(val) =>
                  setExtraSources(extraSources.map((x, j) => (j === i ? val : x)))
                }
                dialogs={dialogs}
                loading={loadingDialogs}
              />
            </div>
            <button
              onClick={() => setExtraSources(extraSources.filter((_, j) => j !== i))}
              className="rounded-lg bg-red-700 hover:bg-red-600 px-3 py-2 text-sm"
            >
              Remove
            </button>
          </div>
        ))}
        <button
          onClick={() => setExtraSources([...extraSources, ""])}
          className="rounded-lg bg-slate-700 hover:bg-slate-600 px-3 py-2 text-sm"
        >
          + Add another source channel
        </button>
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
            {configured.sources?.length
              ? configured.sources
                  .map((x) => `${x.title || ""} (${x.telegram_id})`)
                  .join(", ")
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

      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm space-y-2">
        <p className="text-slate-400 text-xs uppercase">Auto mode</p>
        <p className="text-slate-300">
          Runs continuously until the last post is processed, then waits for new posts and resumes automatically
          when one arrives. It stays on after redeploys until you stop it.
        </p>
        <button
          onClick={toggleWatch}
          className={`rounded-lg px-4 py-2 text-sm font-medium ${
            batch?.watch?.enabled ? "bg-red-600 hover:bg-red-500" : "bg-emerald-600 hover:bg-emerald-500"
          }`}
        >
          {batch?.watch?.enabled ? "Stop auto mode" : "Start auto mode"}
        </button>
        {batch?.watch?.enabled && (
          <p>
            Status: <strong>{{ working: "Processing posts", waiting: "Waiting for new posts", error: "Error", stopped: "Stopped" }[batch.watch.phase] || batch.watch.phase}</strong>
            {" · "}done {batch.watch.processed_total} · failed {batch.watch.failed_total}
            {batch.watch.last_error ? <span className="text-red-300"> · {batch.watch.last_error}</span> : null}
          </p>
        )}
      </div>

      {batch?.progress && (batch.running || batch.watch?.enabled || batch.progress.stage === "finished") && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm space-y-2">
          <p className="text-slate-400 text-xs uppercase">Live progress</p>
          <p>
            Post {batch.progress.post || "—"} · stage:{" "}
            <strong>{STAGES[batch.progress.stage] || batch.progress.stage}</strong>
          </p>
          <p className="text-slate-300">
            Done {batch.progress.posts_done} · Failed {batch.progress.posts_failed} / {batch.progress.posts_total}
          </p>
          {["downloading", "uploading"].includes(batch.progress.stage) && (
            <div>
              <p className="text-xs text-slate-400">
                {batch.progress.file}
                {batch.progress.file_count ? ` (file ${batch.progress.file_index}/${batch.progress.file_count})` : ""}
                {" · "}
                {fmtMB(batch.progress.current)} / {fmtMB(batch.progress.total)} MB · {batch.progress.percent}%
              </p>
              <div className="h-2 w-full rounded bg-slate-800 overflow-hidden">
                <div className="h-2 bg-emerald-500" style={{ width: `${batch.progress.percent}%` }} />
              </div>
            </div>
          )}
          {batch.progress.errors?.length > 0 && (
            <div className="text-red-300 text-xs space-y-1">
              {batch.progress.errors.map((e, i) => (
                <p key={i}>{e}</p>
              ))}
            </div>
          )}
          {batch.last && !batch.running && (
            <p className="text-xs text-slate-400">Result: {JSON.stringify(batch.last)}</p>
          )}
        </div>
      )}

      <button
        onClick={onMakeAdmin}
        className="mr-2 rounded-lg bg-slate-700 hover:bg-slate-600 px-4 py-2 text-sm font-medium"
      >
        Make bot admin in channels
      </button>
      <button
        onClick={onCheckStorage}
        className="rounded-lg bg-slate-700 hover:bg-slate-600 px-4 py-2 text-sm font-medium"
      >
        Check bot access to Storage
      </button>

      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm space-y-3">
        <p className="text-slate-400 text-xs uppercase">Required channels (force join)</p>
        <p className="text-slate-300">
          Users must join every channel listed here before they can use the delivery bot. Add the bot as an
          admin in each channel so that it can verify membership.
        </p>
        <input
          className="w-full rounded-lg bg-slate-900 border border-slate-700 px-3 py-2 text-sm"
          placeholder="Channel link, e.g. https://t.me/mychannel"
          value={joinLink}
          onChange={(e) => setJoinLink(e.target.value)}
        />
        <div className="flex gap-2">
          <input
            className="flex-1 rounded-lg bg-slate-900 border border-slate-700 px-3 py-2 text-sm"
            placeholder="Button name (optional)"
            value={joinTitle}
            onChange={(e) => setJoinTitle(e.target.value)}
          />
          <input
            className="flex-1 rounded-lg bg-slate-900 border border-slate-700 px-3 py-2 text-sm"
            placeholder="Channel ID (private channels only)"
            value={joinId}
            onChange={(e) => setJoinId(e.target.value)}
          />
        </div>
        <button
          onClick={addJoin}
          disabled={!joinLink.trim()}
          className="rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-4 py-2 text-sm font-medium"
        >
          Add channel
        </button>
        <button
          onClick={makeJoinAdmin}
          className="ml-2 rounded-lg bg-slate-700 hover:bg-slate-600 px-4 py-2 text-sm font-medium"
        >
          Make bot admin in these channels
        </button>
        {joins.length === 0 && <p className="text-slate-500">No required channels yet.</p>}
        {joins.map((j) => (
          <div key={j.id} className="flex items-center justify-between rounded-lg border border-slate-800 p-2">
            <span className="break-all">
              {j.title ? `${j.title} · ` : ""}
              {j.link}
              {!j.verifiable ? (
                <span className="text-amber-300"> · cannot verify (add channel ID)</span>
              ) : j.bot_admin ? (
                <span className="text-emerald-300"> · bot is admin</span>
              ) : (
                <span className="text-red-300"> · bot is not admin{j.bot_error ? ` (${j.bot_error})` : ""}</span>
              )}
            </span>
            <button className="text-xs text-red-300 underline ml-2" onClick={() => removeJoin(j.id)}>
              remove
            </button>
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm space-y-2">
        <p className="text-slate-400 text-xs uppercase">Generated links ({links.length})</p>
        {links.length === 0 && <p className="text-slate-500">No links have been generated yet.</p>}
        <div className="space-y-2 max-h-96 overflow-auto">
          {links.map((l) => (
            <div key={l.collection_id} className="rounded-lg border border-slate-800 p-2">
              <p className="text-slate-200">
                Source post #{l.source_message_id}
                {l.title ? ` · ${l.title}` : ""} · {l.files} file(s)
              </p>
              {l.new_link && (
                <p className="break-all">
                  New:{" "}
                  <a className="text-brand-500 underline" href={l.new_link} target="_blank" rel="noreferrer">
                    {l.new_link}
                  </a>{" "}
                  <button className="text-xs text-slate-400 underline" onClick={() => navigator.clipboard?.writeText(l.new_link)}>
                    copy
                  </button>
                </p>
              )}
              {l.old_link && <p className="break-all text-xs text-slate-500">Old: {l.old_link}</p>}
            </div>
          ))}
        </div>
      </div>

      {msg && <p className="text-sm text-slate-300 whitespace-pre-wrap">{msg}</p>}
    </div>
  );
}

export default function System() {
  return (
    <div className="space-y-3 max-w-xl">
      <h2 className="text-xl font-semibold">System</h2>
      <p className="text-sm text-slate-400">
        Database backups run every 12 hours via Celery beat and can also be
        triggered from the Admin Telegram Bot (/backups).
      </p>
      <ul className="text-sm text-slate-300 list-disc pl-5 space-y-1">
        <li>Encrypted snapshots → GitHub database/*.enc</li>
        <li>AES-256-GCM, keys only in Railway env</li>
        <li>Temp media cleaned after verified upload</li>
        <li>Subscription expiry checked every 15 minutes</li>
      </ul>
    </div>
  );
}

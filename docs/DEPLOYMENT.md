# Deployment Guide (Railway)

## Services to create on Railway

1. **API** – Dockerfile build, start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
2. **Worker** – same image, start: `celery -A app.tasks.celery_app.celery_app worker -l info`
3. **Beat** – same image, start: `celery -A app.tasks.celery_app.celery_app beat -l info`
4. **Delivery Bot** – same image, start: `python run_delivery_bot.py`
5. **Admin Bot** – same image, start: `python run_admin_bot.py`
6. **Redis** – Railway Redis plugin
7. **PostgreSQL** – Railway Postgres plugin (recommended over SQLite)

## Environment variables

Copy from `.env.example`. Critical:

- `DATABASE_URL` → Railway Postgres URL (use `postgresql+asyncpg://...`)
- `DATABASE_ENCRYPTION_KEY` → 32-byte base64 key
- `SECRET_KEY`
- `TELEGRAM_API_ID` / `TELEGRAM_API_HASH`
- `DELIVERY_BOT_TOKEN` / `ADMIN_BOT_TOKEN`
- `ADMIN_TELEGRAM_IDS`
- `GITHUB_TOKEN` / `GITHUB_REPO_OWNER` / `GITHUB_REPO_NAME`
- `REDIS_URL` / `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND`
- Channel IDs if not set via dashboard

## Frontend

Deploy the `frontend/` folder as a static site (Railway static, Vercel, or Cloudflare Pages).

Set `VITE_API_URL` to the public API URL (e.g. `https://your-api.up.railway.app/api/v1`).

## Post-deploy checklist

1. Health: `GET /health`
2. Connect Telegram user account via admin UI or API
3. Configure source / processing / final channel IDs
4. Seed plans (automatic on first useful API call or insert manually)
5. Test delivery bot `/start`
6. Test admin bot `/stats` and `/pending`
7. Trigger a manual backup from admin bot
8. Verify `database/*.enc` appears on GitHub

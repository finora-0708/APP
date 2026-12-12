# Telegram Automation + Media Delivery + Subscription SaaS

Production-ready platform for:

- Telegram user-account automation (Telethon)
- Three-channel media pipeline (Source → Processing → Final)
- Automatic media download & re-upload (no forwarding)
- Unique collection deep links (`t.me/BOT?start=COLLECTION_ID`)
- User-facing delivery bot with free usage + subscriptions
- UPI payment flow with admin approval
- Referral & coupon systems
- Encrypted AES-256-GCM database snapshots stored in GitHub
- Admin website (React) + Telegram Admin Bot sharing the same backend
- Railway deployment with automatic temporary file cleanup

## Architecture Overview

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────────┐
│  React Admin    │────▶│   FastAPI API    │◀────│  Admin Bot      │
│  Dashboard      │     │   + Celery       │     │  (python-tg-bot)│
└─────────────────┘     └────────┬─────────┘     └─────────────────┘
                                 │
                    ┌────────────┼────────────┐
                    ▼            ▼            ▼
              ┌──────────┐ ┌─────────┐ ┌──────────────┐
              │ Postgres │ │  Redis  │ │ Telethon     │
              │ / SQLite │ │         │ │ User Client  │
              └────┬─────┘ └─────────┘ └──────────────┘
                   │
                   ▼ (encrypted snapshots)
              ┌──────────┐
              │  GitHub  │  database/*.enc
              │  Repo    │
              └──────────┘
```

## Critical Design Decisions

### Encrypted GitHub Database
- Working store: Railway PostgreSQL (or SQLite for local/dev)
- Persistent backup representation: AES-256-GCM encrypted `.enc` files in `database/`
- Encryption key lives **only** in Railway environment variables
- Atomic GitHub commits, versioned manifests, checksum verification
- Immediate sync on critical events (payments, subscriptions, new links)

### Link Format Compatibility
Existing user-facing deep-link format is **never changed**:

```
https://t.me/DELIVERY_BOT?start=COLLECTION_UNIQUE_ID
```

Only the unique identifier value changes. Old links continue to work.

### Media Pipeline
1. Read source channel (oldest → newest)
2. Extract real clickable URL from caption / buttons
3. Publish cleaned post to processing channel
4. Resolve authorized bot link via connected user account
5. **Download** actual media files to temporary storage
6. **Upload** files to final channel (no forwarding)
7. Generate unique collection link
8. Delete temporary files after verified upload

## Quick Start (Local)

```bash
# 1. Clone & enter
cd telegram-automation

# 2. Backend
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Generate encryption key
python -c "from app.core.encryption import AESGCMEncryptor; print(AESGCMEncryptor.generate_key())"

# 4. Copy env and fill values
cp ../.env.example ../.env
# Edit .env with API IDs, tokens, keys, etc.

# 5. Run API
uvicorn app.main:app --reload --port 8000
```

## Environment Variables

See `.env.example` for the complete list. Required secrets:

| Variable | Purpose |
|----------|---------|
| `SECRET_KEY` | App signing / JWT |
| `DATABASE_ENCRYPTION_KEY` | AES-256-GCM key (base64, 32 bytes) |
| `TELEGRAM_API_ID` / `TELEGRAM_API_HASH` | Telethon |
| `DELIVERY_BOT_TOKEN` | User-facing delivery bot |
| `ADMIN_BOT_TOKEN` | Admin control bot |
| `ADMIN_TELEGRAM_IDS` | Comma-separated admin user IDs |
| `GITHUB_TOKEN` | Repo access for encrypted snapshots |
| `GITHUB_REPO_OWNER` / `GITHUB_REPO_NAME` | Target repository |

## Project Layout

```
telegram-automation/
├── backend/                 # FastAPI + Telethon + workers
│   ├── app/
│   │   ├── api/             # REST endpoints
│   │   ├── core/            # config, encryption, logging, db
│   │   ├── models/          # SQLAlchemy models
│   │   ├── telegram/        # Telethon client manager
│   │   ├── automation/      # 3-channel pipeline (next)
│   │   ├── database_sync/   # Encrypted GitHub snapshots
│   │   ├── payments/        # UPI flow
│   │   └── ...
│   └── requirements.txt
├── frontend/                # React + Tailwind admin dashboard
├── database/                # *.enc snapshots (generated)
├── docs/
│   ├── SETUP.md
│   ├── API.md
│   ├── DEPLOYMENT.md
│   └── SECURITY.md
├── Dockerfile
├── railway.json
└── .env.example
```

## Implementation Status

| Module | Status |
|--------|--------|
| Project structure | ✅ |
| Config + AES-256-GCM encryption | ✅ |
| SQLAlchemy models (all tables) | ✅ |
| Encrypted GitHub sync service | ✅ |
| Telethon login (OTP + 2FA) | ✅ |
| Admin stats API | ✅ |
| Unique ID generation | ✅ |
| 3-channel automation pipeline + media handler | ✅ |
| Delivery bot (deep links, free/sub checks) | ✅ |
| Admin bot (approve/reject, automation, backup) | ✅ |
| Subscription / UPI / Referral / Coupon | ✅ |
| React admin dashboard (Tailwind) | ✅ |
| Celery workers + 12h backups + cleanup | ✅ |
| Railway / Docker Compose config | ✅ |

## Security Notes

- Never commit `.env`, session strings, or plaintext databases
- Session strings are encrypted before storage
- Admin bot verifies Telegram ID on every action
- Encryption keys exist only as Railway secrets
- Temporary media is deleted after verified upload

## License

Private / proprietary – all rights reserved.

# Setup Guide

## Prerequisites

- Python 3.11+
- Node.js 20+ (for frontend)
- Redis (local or Railway)
- Telegram API credentials (https://my.telegram.org)
- Two bot tokens from @BotFather (Delivery + Admin)
- GitHub personal access token with `repo` scope
- Railway account (for production)

## 1. Generate Secrets

```bash
# AES-256 key (32 bytes, base64)
python -c "import os,base64; print(base64.b64encode(os.urandom(32)).decode())"

# App secret key
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

## 2. Telegram Setup

1. Create an application at https://my.telegram.org → note `api_id` and `api_hash`.
2. Create **Delivery Bot** via @BotFather → copy token.
3. Create **Admin Bot** via @BotFather → copy token.
4. Note your personal Telegram numeric user ID (use @userinfobot).

## 3. GitHub Repository

1. Create a private repository (or use this one).
2. Create a fine-grained or classic PAT with `contents:write` on that repo.
3. The `database/` folder will be populated automatically with `.enc` files.

## 4. Local Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Create data dir for SQLite
mkdir -p data

# Copy and edit env
cp ../.env.example ../.env
# Fill all required values

export $(grep -v '^#' ../.env | xargs)   # or use python-dotenv
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Health check: `curl http://localhost:8000/health`

## 5. Connect Telegram User Account

```bash
# Start login
curl -X POST http://localhost:8000/api/v1/telegram/login/start \
  -H "Content-Type: application/json" \
  -d '{"phone": "+91XXXXXXXXXX"}'

# Submit OTP
curl -X POST http://localhost:8000/api/v1/telegram/login/otp \
  -H "Content-Type: application/json" \
  -d '{"phone": "+91XXXXXXXXXX", "code": "12345"}'

# If 2FA required
curl -X POST http://localhost:8000/api/v1/telegram/login/2fa \
  -H "Content-Type: application/json" \
  -d '{"phone": "+91XXXXXXXXXX", "password": "your-2fa-password"}'
```

Session is stored encrypted. Status: `GET /api/v1/telegram/status`

## 6. Frontend (later phase)

```bash
cd frontend
npm install
npm run dev
```

## 7. Production (Railway)

See [DEPLOYMENT.md](DEPLOYMENT.md).

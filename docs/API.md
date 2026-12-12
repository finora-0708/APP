# API Reference

Base URL: `/api/v1`

## Health

- `GET /health` – process health
- `GET /api/v1/health` – includes GitHub sync status

## Telegram User Account

- `POST /api/v1/telegram/login/start` `{ "phone": "+91..." }`
- `POST /api/v1/telegram/login/otp` `{ "phone", "code" }`
- `POST /api/v1/telegram/login/2fa` `{ "phone", "password" }`
- `POST /api/v1/telegram/disconnect`
- `GET /api/v1/telegram/status`

## Admin Dashboard

- `GET /api/v1/admin/stats` – overview counters

## Billing

- `GET /api/v1/billing/plans`
- `POST /api/v1/billing/payments/submit` `{ telegram_id, plan_id, utr_number, coupon_code? }`
- `GET /api/v1/billing/payments/pending`
- `POST /api/v1/billing/payments/{id}/approve` `{ admin_telegram_id, notes? }`
- `POST /api/v1/billing/payments/{id}/reject` `{ admin_telegram_id, notes? }`

## Automation

- `GET /api/v1/automation/channels`
- `POST /api/v1/automation/run-batch` `{ source_channel_id?, processing_channel_id?, final_channel_id?, limit? }`

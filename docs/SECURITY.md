# Security Policy

## Encryption

- **Algorithm**: AES-256-GCM (authenticated encryption)
- **Key storage**: Railway environment variables only
- **Key generation**: `AESGCMEncryptor.generate_key()`
- **Never** store keys, session strings, or plaintext DBs in GitHub

### Encrypted blob format

```
magic (4 bytes "TAE1") + version (1) + nonce_len (1) + nonce (12) + ciphertext+tag
```

Associated data (AAD) binds the table name so a blob cannot be swapped across tables.

## Telegram Sessions

- Session strings produced by Telethon are encrypted with the session encryption key before storage.
- Session material is never returned by the API or Admin Bot.
- Re-login is required if a session becomes unauthorized.

## Admin Authorization

- Admin Bot checks `ADMIN_TELEGRAM_IDS` on every command and callback.
- Destructive actions require explicit confirmation via inline keyboard.
- All admin actions are written to `system_logs`.

## Media Handling

- Temporary files live only on Railway ephemeral filesystem.
- Files are deleted after successful upload verification.
- Original channel posts are never deleted by the platform.

## GitHub Snapshots

- Only encrypted `.enc` files are committed.
- Manifest includes version + SHA-256 checksum of table blobs.
- Restore refuses to apply an older version over a newer local sync.
- Concurrent sync is serialized with an asyncio lock.

## Secrets Checklist

Never commit:

- `.env`
- `*.session` / session strings
- Plaintext `.db` / `.sqlite`
- Encryption keys
- Bot tokens
- GitHub PATs
- UTR / payment credentials

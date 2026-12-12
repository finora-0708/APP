"""Cryptographically secure unique ID generation."""

import secrets
import string


def generate_collection_id(length: int = 16) -> str:
    """Generate a URL-safe unique collection identifier.

    Used in deep links: https://t.me/DELIVERY_BOT?start=COLLECTION_UNIQUE_ID
    Format of the deep link itself is never changed – only the ID value.
    """
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def generate_referral_code(length: int = 10) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))

#!/usr/bin/env python3
"""Entrypoint for the user-facing Delivery Bot."""
from app.telegram.delivery_bot import run_delivery_bot

if __name__ == "__main__":
    run_delivery_bot()

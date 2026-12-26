"""Traveller delivery: confirmed contacts (email, Telegram) and the outbox the courier sends from.

  contacts.py  normalising what the model heard into an address, codes and link tokens (pure functions)
  store.py     the database side, always inside the platform's own tenant transaction (RLS)
  courier.py   the sender: SMTP for email, the Telegram Bot API (long polling) for Telegram

Spec: docs/superpowers/specs/2026-12-26-rbac-traveller-delivery-design.md §3.
"""

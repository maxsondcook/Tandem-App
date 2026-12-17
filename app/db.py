"""Postgres access. Reads DATABASE_URL (Railway sets it when you reference the Postgres service)."""

import os

import psycopg
from psycopg.rows import dict_row


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env or set it in Railway.")
    return url


def fetch_all(sql: str, params: tuple | dict = ()) -> list[dict]:
    with psycopg.connect(database_url(), row_factory=dict_row) as conn:
        return conn.execute(sql, params).fetchall()


def execute(sql: str, params: tuple | dict = ()) -> None:
    with psycopg.connect(database_url()) as conn:
        conn.execute(sql, params)

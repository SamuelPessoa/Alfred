#!/usr/bin/env python3
"""Run DB migration to rename skill.metadata -> skill.metadata_json

This script reads the database URL from config.yaml and executes the
ALTER TABLE statement using psycopg2. It is safe to run multiple times
(it will skip if the target column already exists or the rename fails).
"""
import yaml
import sys
from urllib.parse import urlparse

try:
    import psycopg2
except Exception as e:
    print("psycopg2 not available:", e)
    sys.exit(2)

CFG_PATH = "config.yaml"

with open(CFG_PATH, "r", encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

db_url = cfg.get("database", {}).get("url")
if not db_url:
    print("database.url not found in config.yaml")
    sys.exit(1)

# normalize scheme if contains +psycopg2
db_url_norm = db_url.replace("postgresql+psycopg2://", "postgresql://")
parsed = urlparse(db_url_norm)
user = parsed.username or ""
password = parsed.password or ""
host = parsed.hostname or "localhost"
port = parsed.port or 5432
dbname = parsed.path.lstrip("/")

print(f"Connecting to {host}:{port}/{dbname} as {user}")

conn = None
try:
    conn = psycopg2.connect(host=host, port=port, dbname=dbname, user=user, password=password)
    conn.autocommit = True
    cur = conn.cursor()
    # Check if column "metadata" exists
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='skill' AND column_name='metadata';")
    found = cur.fetchone()
    if not found:
        print('Column "metadata" not found on table skill — nothing to do.')
        sys.exit(0)
    print('Found column metadata — renaming to metadata_json')
    cur.execute('ALTER TABLE skill RENAME COLUMN metadata TO metadata_json;')
    print('Rename executed successfully')
except Exception as exc:
    print('Migration failed:', exc)
    sys.exit(3)
finally:
    if conn:
        conn.close()

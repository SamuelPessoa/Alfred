"""Cria a extensão pgvector e as tabelas do ORM. Rode uma vez antes do primeiro uso.

    python scripts/setup_db.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml

from atlas.memory.db import Database

if __name__ == "__main__":
    with open("config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    db = Database(cfg["database"]["url"])
    db.init()
    print("Banco inicializado: extensão pgvector + tabelas criadas.")

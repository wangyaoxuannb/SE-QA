# -*- coding: utf-8 -*-
import sys
from pathlib import Path
ROOT = Path(r'C:\Users\Administrator\Desktop\SE-QA课程作业系统')
sys.path.insert(0, str(ROOT))
from sqlalchemy import create_engine, text
from app.core.config import get_config

cfg = get_config()
eng = create_engine(cfg.database.url, future=True)
with eng.connect() as conn:
    for t in ["users", "documents", "knowledge_units", "messages", "sessions"]:
        n = conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
        print(f"{t}: {n}")
    print("--- 用户 ---")
    for r in conn.execute(text("SELECT username, role, is_active FROM users")):
        print(" ", tuple(r))
eng.dispose()

for mod in ["multipart", "cryptography", "jose", "bcrypt", "passlib"]:
    try:
        __import__(mod)
        print(f"模块 {mod}: 已装")
    except ImportError:
        print(f"模块 {mod}: 缺失")

# -*- coding: utf-8 -*-
import sys
from pathlib import Path
ROOT = Path(r'C:\Users\Administrator\Desktop\SE-QA课程作业系统')
sys.path.insert(0, str(ROOT))
from sqlalchemy import create_engine, text
from app.core.config import get_config

cfg = get_config()
url = cfg.database.url
eng = create_engine(url, future=True)
try:
    with eng.connect() as conn:
        v = conn.execute(text("SELECT 1")).scalar()
        print('连接成功 SELECT 1 =', v)
        rows = conn.execute(text("SHOW TABLES")).fetchall()
        print('表数量=', len(rows))
        for r in rows:
            print('  表:', r[0])
except Exception as e:
    print('连接/查询失败:', type(e).__name__, e)
finally:
    eng.dispose()

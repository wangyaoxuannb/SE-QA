# -*- coding: utf-8 -*-
"""解析模板段落与表格结构，落盘供人工核对。"""
from docx import Document
import pathlib, json

SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\4. 软件测试报告模板.docx'
OUT = pathlib.Path(r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\test_report_work')

doc = Document(SRC)

lines = []
lines.append('==== 段落 ====')
for i, p in enumerate(doc.paragraphs):
    lines.append(f'[{i}] style={p.style.name!r} | text={p.text!r}')

lines.append('')
lines.append('==== 表格 ====')
for ti, t in enumerate(doc.tables):
    lines.append(f'--- 表{ti}  {len(t.rows)}行 x {len(t.columns)}列 ---')
    for ri, row in enumerate(t.rows):
        cells = [c.text.strip() for c in row.cells]
        lines.append(f'  行{ri}: {cells}')

(OUT / 'template_dump.txt').write_text('\n'.join(lines), encoding='utf-8')
print('paragraphs=', len(doc.paragraphs), 'tables=', len(doc.tables))

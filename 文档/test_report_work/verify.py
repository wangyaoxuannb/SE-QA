# -*- coding: utf-8 -*-
from docx import Document
import pathlib

OUT = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(OUT)
lines = []
for i, p in enumerate(doc.paragraphs):
    if p.text.strip():
        lines.append(f'[{i}] {p.text}')

lines.append('')
for ti, t in enumerate(doc.tables):
    lines.append(f'--- 表{ti} {len(t.rows)}行 ---')
    for ri, row in enumerate(t.rows):
        cells = [c.text.strip() for c in row.cells]
        lines.append(f'  {ri}: {cells}')

# 占位残留检查
full = '\n'.join(p.text for p in doc.paragraphs)
for t in doc.tables:
    for row in t.rows:
        for c in row.cells:
            full += '\n' + c.text
import re
leftover = re.findall(r'<[^>]*>', full)
lines.append('')
lines.append('占位残留: ' + repr(leftover))

out = pathlib.Path(r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\test_report_work\verify_dump.txt')
out.write_text('\n'.join(lines), encoding='utf-8')
print('done, leftover=', leftover)

# -*- coding: utf-8 -*-
from docx import Document
import pathlib
SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\软件工程课程知识库问答系统-软件设计规格说明书.docx'
doc = Document(SRC)
lines = []
for i, p in enumerate(doc.paragraphs):
    s = p.style.name
    if s.startswith('toc') or s.startswith('Heading') or '标题' in s:
        # 制表位拆分
        parts = p.text.split('\t')
        lines.append(f'[{i}] style={s!r} parts={parts}')
out = pathlib.Path(r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\test_report_work\design_full.txt')
out.write_text('\n'.join(lines), encoding='utf-8')
print('rows=', len(lines))

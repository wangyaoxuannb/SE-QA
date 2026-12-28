# -*- coding: utf-8 -*-
from docx import Document
import re, pathlib
SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\软件工程课程知识库问答系统-软件设计规格说明书.docx'
doc = Document(SRC)
pat = re.compile(r'^(\d+)(\.\d+){0,3}[、\u3000．.]')
lines = []
for i, p in enumerate(doc.paragraphs):
    t = p.text.strip()
    if not t:
        continue
    style = p.style.name
    if pat.match(t) or style.startswith('Heading') or '标题' in style:
        lines.append(f'[{i}] style={style!r} | {t}')
out = pathlib.Path(r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\test_report_work\design_toc.txt')
out.write_text('\n'.join(lines), encoding='utf-8')
print('paras=', len(doc.paragraphs), 'headings=', len(lines))

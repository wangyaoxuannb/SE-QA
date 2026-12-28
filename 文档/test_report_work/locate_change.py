# -*- coding: utf-8 -*-
from docx import Document
import pathlib

files = [
    r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx',
    r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\SE-QA系统操作手册.docx',
]
for f in files:
    doc = Document(f)
    print('===', pathlib.Path(f).name, 'tables=', len(doc.tables))
    for ti, t in enumerate(doc.tables):
        head = [c.text.strip() for c in t.rows[0].cells]
        print(f'  表{ti} {len(t.rows)}行 head={head}')
    # 段落含变更历史
    for p in doc.paragraphs:
        if '变更' in p.text or '版本' in p.text:
            print('  段落:', p.text)

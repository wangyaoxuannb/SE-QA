# -*- coding: utf-8 -*-
from docx import Document
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\SE-QA系统操作手册.docx'
doc = Document(SRC)
for i, p in enumerate(doc.paragraphs):
    if p.style.name.startswith(('toc', 'Heading')):
        print(f'[{i}] {p.style.name!r} {p.text!r}')

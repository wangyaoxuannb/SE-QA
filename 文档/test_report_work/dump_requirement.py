# -*- coding: utf-8 -*-
from docx import Document
import re
SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\软件工程课程知识库问答系统-软件需求规格说明书.docx'
doc = Document(SRC)
pat = re.compile(r'^\s*\d+(?:\.\d+){0,3}\s*[、\u3000．. ]')
for i, p in enumerate(doc.paragraphs):
    t = p.text.strip()
    if p.style.name.startswith(('toc', 'Heading')) or pat.match(t):
        print(f'[{i}] {p.style.name!r} {t[:42]!r}')

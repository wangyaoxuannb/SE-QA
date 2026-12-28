# -*- coding: utf-8 -*-
import re
from docx import Document
SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\软件工程课程知识库问答系统-软件设计规格说明书.docx'
doc = Document(SRC)
pat = re.compile(r'^\s*\d+(?:\.\d+){0,3}\s*[、\u3000．. ]')
for i, p in enumerate(doc.paragraphs):
    t = p.text.strip()
    if pat.match(t):
        print(f'[{i}] {p.style.name!r} {t[:40]!r}')

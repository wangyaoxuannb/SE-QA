# -*- coding: utf-8 -*-
import re, unicodedata
from docx import Document
SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\软件工程课程知识库问答系统-软件设计规格说明书.docx'
doc = Document(SRC)

def norm(s):
    s = s.split('\t')[0]
    s = unicodedata.normalize('NFKC', s)
    return re.sub(r'\s+', '', s)

toc, head = [], []
for p in doc.paragraphs:
    if p.style.name.startswith('toc'):
        toc.append(norm(p.text))
    elif p.style.name.startswith('Heading'):
        head.append(norm(p.text))

print('目录条数=', len(toc), ' 标题数=', len(head))
for i, (a, b) in enumerate(zip(toc, head)):
    flag = 'OK' if a == b else 'DIFF'
    print(f'{flag}  目录={a!r}  正文={b!r}')
if len(toc) != len(head):
    print('数量不一致：目录多', set(toc)-set(head), '正文多', set(head)-set(toc))

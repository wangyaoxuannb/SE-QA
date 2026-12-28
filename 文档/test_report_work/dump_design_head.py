# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\软件工程课程知识库问答系统-软件设计规格说明书.docx'
doc = Document(SRC)
body = doc.element.body
print('fldChar=', len(body.findall('.//' + qn('w:fldChar'))))
print('instrText=', [t.text for t in body.findall('.//' + qn('w:instrText'))])
for i, p in enumerate(doc.paragraphs[:45]):
    print(f'[{i}] style={p.style.name!r} text={p.text!r}')
print('--- 所有 Heading 段落（含编号外）---')
for i, p in enumerate(doc.paragraphs):
    if p.style.name.startswith('Heading'):
        print(f'[{i}] {p.style.name!r} {p.text!r}')

# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\软件工程课程知识库问答系统-软件设计规格说明书.docx'
doc = Document(SRC)
for p in doc.paragraphs:
    if p.style.name.startswith('toc'):
        texts = [t.text or '' for t in p._p.findall('.//' + qn('w:t'))]
        anchors = [h.get(qn('w:anchor')) for h in p._p.findall('.//' + qn('w:hyperlink'))]
        print(repr(''.join(texts)), 'anchor=', anchors)

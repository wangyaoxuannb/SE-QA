# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
for i, p in enumerate(doc.paragraphs[:50]):
    anchors = [h.get(qn('w:anchor')) for h in p._p.findall('.//' + qn('w:hyperlink'))]
    links = len(p._p.findall('.//' + qn('w:hyperlink')))
    if p.text.strip() or links:
        print(f'[{i}] style={p.style.name!r} links={links} anchor={anchors} text={p.text!r}')

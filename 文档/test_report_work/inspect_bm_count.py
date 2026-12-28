# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
import lxml.etree as ET
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
body = doc.element.body
starts = body.findall('.//' + qn('w:bookmarkStart'))
ends = body.findall('.//' + qn('w:bookmarkEnd'))
print('bookmarkStart=', len(starts), ' bookmarkEnd=', len(ends))
print('End names=', [e.get(qn('w:name')) for e in ends])
p51 = doc.paragraphs[51]._p
# 列出子元素顺序
for ch in p51:
    tag = ET.QName(ch).localname
    if tag in ('bookmarkStart', 'bookmarkEnd', 'r', 'hyperlink'):
        name = ch.get(qn('w:name')) if tag.startswith('bookmark') else ''
        txt = ''.join(t.text or '' for t in ch.findall('.//' + qn('w:t')))
        print(tag, name, repr(txt))

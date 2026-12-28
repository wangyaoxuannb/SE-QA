# -*- coding: utf-8 -*-
import re, unicodedata
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
body = doc.element.body
start_name = {b.get(qn('w:name')): None for b in body.findall('.//' + qn('w:bookmarkStart'))}
# 书签所在段落标题
title = {}
for p in doc.paragraphs:
    for b in p._p.findall('.//' + qn('w:bookmarkStart')):
        title[b.get(qn('w:name'))] = p.text
for p in doc.paragraphs:
    for h in p._p.findall('.//' + qn('w:hyperlink')):
        a = h.get(qn('w:anchor'))
        txt = ''.join(t.text or '' for t in h.findall('.//' + qn('w:t')))
        ttl = title.get(a, '')
        flag = 'OK' if txt.replace(' ', '') == ttl.replace(' ', '').replace('\u3000', '') else 'DIFF'
        print(f'{flag} 目录={txt!r} 正文={ttl!r}')

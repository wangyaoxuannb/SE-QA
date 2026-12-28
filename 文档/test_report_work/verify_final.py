# -*- coding: utf-8 -*-
import re
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
body = doc.element.body
start_name = {b.get(qn('w:name')): b.get(qn('w:id')) for b in body.findall('.//' + qn('w:bookmarkStart'))}
end_ids = {b.get(qn('w:id')) for b in body.findall('.//' + qn('w:bookmarkEnd'))}
title = {}
for p in doc.paragraphs:
    for b in p._p.findall('.//' + qn('w:bookmarkStart')):
        title[b.get(qn('w:name'))] = p.text.strip()

anchors = []
print('=== 目录条目校验 ===')
for p in doc.paragraphs:
    for h in p._p.findall('.//' + qn('w:hyperlink')):
        a = h.get(qn('w:anchor'))
        txt = ''.join(t.text or '' for t in h.findall('.//' + qn('w:t')))
        anchors.append(a)
        bid = start_name.get(a)
        closed = bid in end_ids
        same = txt == title.get(a, '')
        print(f'{"OK" if closed and same else "DIFF"} {a} closed={closed} 目录={txt!r} 标题={title.get(a)!r}')
print('条目数=', len(anchors), ' 书签缺失=', [a for a in anchors if a not in start_name], ' 未闭合=', [a for a in anchors if start_name.get(a) not in end_ids])
extra = set(start_name) - set(anchors) - {'_GoBack'}
print('未引用书签=', extra)

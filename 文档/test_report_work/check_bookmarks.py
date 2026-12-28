# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\软件工程课程知识库问答系统-软件设计规格说明书.docx'
doc = Document(SRC)
body = doc.element.body

# 1) 目录段内 hyperlink anchor
print('=== 目录 hyperlink anchor 顺序 ===')
toc_anchors = []
for p in doc.paragraphs:
    if p.style.name.startswith('toc'):
        anchors = [h.get(qn('w:anchor')) for h in p._p.findall('.//' + qn('w:hyperlink'))]
        toc_anchors += anchors
        print(p.text, '->', anchors)

# 2) 所有 bookmarkStart 名称与所在段落文本
print('\n=== bookmarkStart 位置 ===')
from collections import defaultdict
bookmap = {}
for i, p in enumerate(doc.paragraphs):
    for b in p._p.findall('.//' + qn('w:bookmarkStart')):
        name = b.get(qn('w:name'))
        bookmap[name] = (i, p.text, p.style.name)
for name, (i, t, s) in bookmap.items():
    print(name, 'para', i, s, repr(t))

# 3) 目录引用书签是否都存在
print('\n=== 缺失书签 ===')
for a in toc_anchors:
    if a not in bookmap:
        print('缺失:', a)
print('目录 anchor 数=', len(toc_anchors), ' 书签数=', len(bookmap))

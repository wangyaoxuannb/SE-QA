# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
body = doc.element.body
print('fldChar=', len(body.findall('.//' + qn('w:fldChar'))))
print('instrText=', [t.text for t in body.findall('.//' + qn('w:instrText'))])
print('--- 段落（目录/标题/超链接）---')
for i, p in enumerate(doc.paragraphs):
    s = p.style.name
    if s.startswith(('toc', 'Heading')) or p.text.strip() == '目录':
        anchors = [h.get(qn('w:anchor')) for h in p._p.findall('.//' + qn('w:hyperlink'))]
        print(f'[{i}] {s!r} {p.text!r} anchor={anchors}')
print('--- 书签清单 ---')
books = []
for i, p in enumerate(doc.paragraphs):
    for b in p._p.findall('.//' + qn('w:bookmarkStart')):
        books.append((b.get(qn('w:name')), i, p.text[:30]))
for n, i, t in books:
    print(n, i, repr(t))

# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(TARGET)
body = doc.element.body

bookmarks = [b.get(qn('w:name')) for b in body.findall('.//' + qn('w:bookmarkStart'))]
print('书签数量=', len(bookmarks))

links = []
for h in body.findall('.//' + qn('w:hyperlink')):
    anchor = h.get(qn('w:anchor'))
    txt = ''.join(t.text or '' for t in h.findall('.//' + qn('w:t')))
    links.append((anchor, txt))
print('目录链接数量=', len(links))
for a, t in links:
    ok = a in bookmarks
    print(f'  {a} 锚点有效={ok}  {t}')

missing = [a for a, _ in links if a not in bookmarks]
print('缺失锚点=', missing)

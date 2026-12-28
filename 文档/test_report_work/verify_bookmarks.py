# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
W = qn('w:bookmarkStart'), qn('w:bookmarkEnd')
anchor_order = []
for p in doc.paragraphs:
    for h in p._p.findall('.//' + qn('w:hyperlink')):
        anchor_order.append(h.get(qn('w:anchor')))

# 书签位置与起止
starts, ends = {}, {}
for i, p in enumerate(doc.paragraphs):
    for b in p._p.findall('.//' + qn('w:bookmarkStart')):
        starts[b.get(qn('w:name'))] = (i, p.text)
    for b in p._p.findall('.//' + qn('w:bookmarkEnd')):
        ends[b.get(qn('w:name'))] = i

print('目录条目数=', len(anchor_order))
missing = [a for a in anchor_order if a not in starts]
print('缺失书签=', missing)
for a in anchor_order:
    if a in starts:
        i, t = starts[a]
        end = ends.get(a)
        ok = 'OK' if end == i else f'END={end}'
        print(f'{a} 段{i} {ok} 标题={t[:24]!r}')
# 未被目录引用的书签
extra = set(starts) - set(anchor_order)
print('未引用书签=', extra)

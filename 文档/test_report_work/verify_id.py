# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
body = doc.element.body
start_id = {b.get(qn('w:id')): b.get(qn('w:name')) for b in body.findall('.//' + qn('w:bookmarkStart'))}
end_ids = {b.get(qn('w:id')) for b in body.findall('.//' + qn('w:bookmarkEnd'))}
print('start 数=', len(start_id), ' end 数=', len(end_ids))
missing_end = [f'{n}(id={i})' for i, n in start_id.items() if i not in end_ids]
missing_start = [i for i in end_ids if i not in start_id]
print('缺 end=', missing_end)
print('缺 start=', missing_start)

anchors = []
for p in doc.paragraphs:
    for h in p._p.findall('.//' + qn('w:hyperlink')):
        anchors.append(h.get(qn('w:anchor')))
name_to_id = {n: i for i, n in start_id.items()}
print('目录条目=', len(anchors))
for a in anchors:
    i = name_to_id.get(a)
    print(a, 'id=', i, '闭合=', i in end_ids)

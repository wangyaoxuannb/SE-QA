# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(TARGET)
for b in doc.element.body.findall('.//' + qn('w:bookmarkStart')):
    # 找所在段落文本
    p = b.getparent()
    while p is not None and p.tag != qn('w:p'):
        p = p.getparent()
    txt = ''.join(t.text or '' for t in p.findall('.//' + qn('w:t'))) if p is not None else ''
    print(b.get(qn('w:id')), b.get(qn('w:name')), '|', txt[:30])

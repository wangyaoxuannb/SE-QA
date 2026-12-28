# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(TARGET)
for i, p in enumerate(doc.paragraphs[:35]):
    has_hyper = p._element.find(qn('w:hyperlink')) is not None
    print(f'[{i}] hyper={has_hyper} indent={p.paragraph_format.left_indent} text={p.text!r}')

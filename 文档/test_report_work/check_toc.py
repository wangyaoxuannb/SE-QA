# -*- coding: utf-8 -*-
from docx import Document
TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(TARGET)
for i, p in enumerate(doc.paragraphs[40:62], start=40):
    print(f'[{i}] style={p.style.name!r} text={p.text!r}')

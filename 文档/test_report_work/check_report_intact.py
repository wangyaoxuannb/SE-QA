# -*- coding: utf-8 -*-
from docx import Document
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
print('paras=', len(doc.paragraphs), 'tables=', len(doc.tables))
print('前几条目录:')
for p in doc.paragraphs[21:26]:
    print(' ', repr(p.text))

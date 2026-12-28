# -*- coding: utf-8 -*-
from docx import Document
import pathlib
TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(TARGET)
t = doc.tables[0]
for ri, row in enumerate(t.rows):
    print(ri, [c.text.strip() for c in row.cells])

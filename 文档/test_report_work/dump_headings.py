# -*- coding: utf-8 -*-
from docx import Document
import re
TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(TARGET)
pat = re.compile(r'^\d+(\.\d+){0,2}[、\u3000]')
for i, p in enumerate(doc.paragraphs):
    t = p.text.strip()
    if pat.match(t):
        print(f'[{i}] {t!r}')

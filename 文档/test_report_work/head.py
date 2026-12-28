# -*- coding: utf-8 -*-
from docx import Document
import pathlib
files = [
    r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx',
    r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\SE-QA系统操作手册.docx',
]
for f in files:
    doc = Document(f)
    print('===', pathlib.Path(f).name, 'paras=', len(doc.paragraphs))
    for i, p in enumerate(doc.paragraphs[:12]):
        print(f'  [{i}] style={p.style.name!r} text={p.text!r}')

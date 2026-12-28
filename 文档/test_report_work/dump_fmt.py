# -*- coding: utf-8 -*-
from docx import Document
import pathlib

SRC = r'C:\Users\Administrator\Desktop\课件\软件工程\4. 软件测试报告模板.docx'
doc = Document(SRC)

p = doc.paragraphs[25]
print('P25 text=', p.text)
print('P25 style=', p.style.name)
for r in p.runs:
    print('  run rPr=', r._element.find('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rPr').xml if r._element.find('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rPr') is not None else None)

t = doc.tables[7]
c = t.rows[1].cells[0]
print('T7 cell0=', c.text)
for pp in c.paragraphs:
    for r in pp.runs:
        rpr = r._element.find('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rPr')
        print('  cell run rPr=', rpr.xml if rpr is not None else None)

# 检查默认样式字体
st = doc.styles['Normal']
print('Normal font name=', st.font.name, 'size=', st.font.size)

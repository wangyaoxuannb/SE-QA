# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
import lxml.etree as ET
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
# 目录条目 22 的 hyperlink XML
p = doc.paragraphs[22]
h = p._p.find('.//' + qn('w:hyperlink'))
print(ET.tostring(h, pretty_print=True, encoding='unicode'))
# 书签段 51 的 XML（书签起止是否包裹标题 run）
p51 = doc.paragraphs[51]
print('--- para 51 ---')
print(ET.tostring(p51._p, pretty_print=True, encoding='unicode')[:1500])

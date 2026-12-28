# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
import lxml.etree as ET
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
doc = Document(SRC)
body = doc.element.body
ends = body.findall('.//' + qn('w:bookmarkEnd'))
print(ET.tostring(ends[0], pretty_print=True, encoding='unicode'))
starts = body.findall('.//' + qn('w:bookmarkStart'))
print(ET.tostring(starts[0], pretty_print=True, encoding='unicode'))

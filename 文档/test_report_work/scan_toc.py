# -*- coding: utf-8 -*-
from docx import Document
from docx.oxml.ns import qn
import pathlib

files = [
    r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx',
    r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\SE-QA系统操作手册.docx',
]
for f in files:
    doc = Document(f)
    print('===', pathlib.Path(f).name)
    body = doc.element.body
    # 是否含 TOC 域
    has_toc = bool(body.findall('.//' + qn('w:fldChar')))
    print('  fldChar 数量=', len(body.findall('.//' + qn('w:fldChar'))),
          'instrText=', [t.text for t in body.findall('.//' + qn('w:instrText'))])
    for i, p in enumerate(doc.paragraphs):
        t = p.text.strip()
        if t in ('目录',) or '目录' in t or p.style.name.startswith('Heading') or '标题' in p.style.name:
            print(f'  [{i}] style={p.style.name!r} text={t!r}')

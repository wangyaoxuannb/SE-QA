# -*- coding: utf-8 -*-
from docx import Document
import pathlib
files = {
    'report': r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx',
    'manual': r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\SE-QA系统操作手册.docx',
}
for k, f in files.items():
    doc = Document(f)
    print('===', k, 'paras=', len(doc.paragraphs))
    for i, p in enumerate(doc.paragraphs[:8]):
        print(f'  [{i}] style={p.style.name!r} text={p.text!r}')
    # 是否有目录标题 / TOC 域
    has_toc = any(p.text.strip() == '目录' for p in doc.paragraphs)
    fld = doc.element.body.findall('.//' + '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}fldChar')
    print('  含“目录”标题=', has_toc, ' fldChar=', len(fld))

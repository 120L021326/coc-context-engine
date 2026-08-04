import zipfile, os
from xml.etree import ElementTree as ET

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
BASE = r'C:\Users\Administrator\coc\mod\噤声区\CoC——噤声区'
OUT = r'C:\Users\Administrator\coc\build\modules\噤声区.txt'

def extract_docx(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read('word/document.xml').decode('utf-8')
    root = ET.fromstring(xml)
    paras = []
    for p in root.iter(W + 'p'):
        texts = [t.text or '' for t in p.iter(W + 't')]
        line = ''.join(texts)
        if line.strip():
            paras.append(line)
    return '\n'.join(paras)

files = [
    'coc——噤声区.docx',
    '节奏调控.docx',
    '模组原创怪物——Selkäranka（萨尔卡兰卡）.docx',
    '邮箱附件.docx',
    '鸟类DNA检测.docx',
    'AY542航班失事初步报告.docx',
]

parts = []
for fn in files:
    path = os.path.join(BASE, fn)
    parts.append(f'########## 文件：{fn} ##########')
    parts.append(extract_docx(path))
    parts.append('')

with open(OUT, 'w', encoding='utf-8') as f:
    f.write('\n'.join(parts))

print('written:', OUT)
print('chars:', sum(len(p) for p in parts))

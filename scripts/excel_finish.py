"""Add print settings, external catalogue links and Excel view options."""
import json, zipfile, re
from xml.etree import ElementTree as ET
X='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
ET.register_namespace('x',X[1:-1])
ET.register_namespace('r',R)
def xml(root):
    return ET.tostring(root,encoding='utf-8',xml_declaration=True)
def finalize(w,target):
    d=json.loads((w/'data.json').read_text(encoding='utf8'))
    with zipfile.ZipFile(w/'raw.xlsx') as src,zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as out:
        for key in src.namelist():
            buf=src.read(key)
            if key=='xl/workbook.xml':
                root=ET.fromstring(buf)
                root.find(X+'sheets')[-1].set('state','hidden')
                defs=ET.SubElement(root,X+'definedNames')
                ET.SubElement(defs,X+'definedName',name='_xlnm.Print_Area',localSheetId='0').text="'Заказ'!$B$2:$M$"+str(len(d['rows'])+12)
                ET.SubElement(defs,X+'definedName',name='_xlnm.Print_Titles',localSheetId='0').text="'Заказ'!$12:$12"
                ET.SubElement(root,X+'calcPr',calcMode='auto',fullCalcOnLoad='1')
                buf=xml(root)
            if re.fullmatch('xl/worksheets/sheet[1-6].xml',key):
                n=int(key[-5])
                root=ET.fromstring(buf)
                view=root.find('.//'+X+'sheetView')
                view.set('zoomScale','85')
                pane=view.find(X+'pane')
                pane.attrib.update(xSplit='2',topLeftCell='C'+str(int(pane.get('ySplit'))+1),activePane='bottomRight')
                if n==1:
                    for col in root.find(X+'cols'):
                        if int(col.get('min')) in (16,17):col.set('hidden','1')
                    ET.SubElement(root.find(X+'sheetPr'),X+'pageSetUpPr',fitToPage='1')
                    ET.SubElement(root,X+'pageSetup',orientation='landscape',paperSize='9',fitToWidth='1',fitToHeight='0')
                if n in (3,4):
                    rel=ET.Element('Relationships',xmlns='http://schemas.openxmlformats.org/package/2006/relationships')
                    links=ET.Element(X+'hyperlinks')
                    ids={}
                    for i,row in enumerate(d['alts'] if n==3 else d['prices']):
                        url=row[4 if n==3 else 11]
                        if not re.match(r'^https?://(?:www\.)?(?:icdarom|platan|promelec|electronshik|elitan)\.ru/',url or '',re.I):continue
                        if url not in ids:
                            ids[url]='rId'+str(len(ids)+1)
                            ET.SubElement(rel,'Relationship',Id=ids[url],TargetMode='External',Target=url,Type=R+'/hyperlink')
                        ET.SubElement(links,X+'hyperlink',{'{'+R+'}id':ids[url],'ref':'H'+str(i+7) if n==3 else 'R'+str(i+6)})
                    if ids:
                        root.insert(list(root).index(root.find(X+'pageMargins')),links)
                        out.writestr('xl/worksheets/_rels/sheet%d.xml.rels'%n,xml(rel))
                buf=xml(root)
            out.writestr(key,buf)


"""Static PDF checks; visual sign-off remains a separate human/assistant review."""
from pathlib import Path
import re,json,hashlib
from pypdf import PdfReader
import pdfplumber
P=Path(__file__).resolve().parents[1];f=P/'SteerArco_Production_Specification.pdf'
r=PdfReader(f);source=(P/'SteerArco_Production_Specification.md').read_text();sections=source.split('<!-- page -->')
assert len(r.pages)==len(sections)==56
assert len(r.outline)==56
for i,d in enumerate(r.outline):assert r.get_destination_page_number(d)==i
index={p.indirect_reference.idnum:i+1 for i,p in enumerate(r.pages)}
toc=[];web=[]
for i,page in enumerate(r.pages):
 for annot in page.get('/Annots',[]):
  a=annot.get_object()
  if '/Dest' in a:
   target=a['/Dest'][0];assert target.idnum in index
   if i==1:toc.append(index[target.idnum])
  if a.get('/A',{}).get('/S')=='/URI':web.append(a['/A']['/URI'])
expected=[];seen=set()
for i,x in enumerate(sections):
 m=re.search(r'^# (\d+)\.',x,re.M)
 if m and m.group(1) not in seen:seen.add(m.group(1));expected.append(i+1)
assert sorted(toc)==sorted(expected) and len(toc)==48
violations=[]
with pdfplumber.open(f) as pdf:
 for i,page in enumerate(pdf.pages):
  for c in page.chars:
   if c['x0']<42.5 or c['x1']>page.width-42.5 or c['top']<13 or c['bottom']>page.height-12:
    violations.append({'page':i+1,'character':c['text'],'bounds':[c['x0'],c['top'],c['x1'],c['bottom']]})
assert not violations,violations[:15]
report={'schema_version':'steerarco.pdf_qa/1','file_sha256':hashlib.sha256(f.read_bytes()).hexdigest(),'page_count':len(r.pages),'outline_entries':len(r.outline),'toc_links':len(toc),'external_links':len(web),'bounds_violations':violations,'static_result':'PASS','visual_review':{'status':'NOT_RUN_BY_THIS_SCRIPT','note':'Record rendered-page review separately; this script cannot assess typography or UI meaning.'}}
(P/'tests/pdf_qa_report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))

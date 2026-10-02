"""Rebuild the specification and editable vector wireframes from Markdown.
Requires reportlab; DejaVu fonts. Exact authored page boundaries are intentional.
"""
from pathlib import Path
import re,html,json
from reportlab.pdfgen import canvas
from reportlab.platypus import BaseDocTemplate,PageTemplate,Frame,Paragraph,Spacer,PageBreak,Table,TableStyle,Preformatted,KeepTogether
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.graphics.shapes import Drawing,Rect,String,Line,Polygon,Circle
from reportlab.graphics import renderSVG

P=Path(__file__).resolve().parents[1]
FONT=Path('/usr/share/fonts/truetype/dejavu')
for name,file in [('Body','DejaVuSans.ttf'),('Bold','DejaVuSans-Bold.ttf'),('Italic','DejaVuSans-Oblique.ttf'),('Mono','DejaVuSansMono.ttf')]:
 pdfmetrics.registerFont(TTFont(name,str(FONT/file if (FONT/file).exists() else FONT/'DejaVuSans.ttf')))
pdfmetrics.registerFontFamily('Body',normal='Body',bold='Bold',italic='Italic',boldItalic='Bold')
W,H=A4;M=43;CW=W-2*M
INK=colors.HexColor('#152C3B');TEAL=colors.HexColor('#007C83');MUTED=colors.HexColor('#536A79');LIGHT=colors.HexColor('#ECF3F5');LINE=colors.HexColor('#CEDBDF');AMBER=colors.HexColor('#9B5F09');PURPLE=colors.HexColor('#69539A')
styles={
 'body':ParagraphStyle('body',fontName='Body',fontSize=9.3,leading=13.25,textColor=INK,spaceAfter=8),
 'list':ParagraphStyle('list',fontName='Body',fontSize=9.3,leading=13.25,textColor=INK,leftIndent=13,firstLineIndent=-13,spaceAfter=6),
 'h1':ParagraphStyle('h1',fontName='Bold',fontSize=21,leading=26,textColor=INK,spaceAfter=16,keepWithNext=True),
 'h2':ParagraphStyle('h2',fontName='Bold',fontSize=13,leading=17,textColor=TEAL,spaceBefore=7,spaceAfter=10,keepWithNext=True),
 'cell':ParagraphStyle('cell',fontName='Body',fontSize=8.15,leading=11.3,textColor=INK,spaceAfter=0),
 'th':ParagraphStyle('th',fontName='Bold',fontSize=8.1,leading=11,textColor=colors.white,spaceAfter=0),
 'toc':ParagraphStyle('toc',fontName='Body',fontSize=8.15,leading=11.5,textColor=INK,spaceAfter=4),
 'code':ParagraphStyle('code',fontName='Mono',fontSize=7.6,leading=10.8,textColor=INK,leftIndent=8,rightIndent=5,spaceBefore=5,spaceAfter=10,backColor=LIGHT,borderPadding=8),
 'cover':ParagraphStyle('cover',fontName='Bold',fontSize=43,leading=48,textColor=INK,spaceAfter=18),
}
def md(t):
 # Protect inline code and links before escaping other text.
 bits=[]
 def keep(x):bits.append(x);return '\x01'+str(len(bits)-1)+'\x02'
 t=re.sub(r'`([^`]+)`',lambda m:keep('<font name="Mono" size="8.0">'+html.escape(m.group(1))+'</font>'),t)
 t=re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)',lambda m:keep('<link href="'+html.escape(m.group(2),quote=True)+'" color="#007C83">'+html.escape(m.group(1))+'</link>'),t)
 t=html.escape(t)
 t=re.sub(r'\*\*(.+?)\*\*',r'<b>\1</b>',t)
 t=re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)',r'<i>\1</i>',t)
 t=re.sub(r'(\d+)',lambda m:bits[int(m.group(1))],t)
 return t

def p(t,style='body'):return Paragraph(md(t),styles[style])

def draw_layout(kind):
 d=Drawing(CW,230);d.add(Rect(0,0,CW,230,rx=5,ry=5,fillColor=colors.white,strokeColor=LINE));d.add(Rect(0,207,CW,23,fillColor=INK,strokeColor=None))
 def text(x,y,t,size=8,font='Body',color=INK):d.add(String(x,y,t,fontName=font,fontSize=size,fillColor=color))
 def badge(x,y,l,color=TEAL):
  d.add(Circle(x,y,8,fillColor=color,strokeColor=None));text(x-2.7,y-2.9,l,8,'Bold',colors.white)
 def box(x,y,w,h,title,lines=(),mark=None,tint=LIGHT):
  d.add(Rect(x,y,w,h,rx=3,ry=3,fillColor=tint,strokeColor=LINE));text(x+10,y+h-16,title,8.2,'Bold')
  for i,l in enumerate(lines):text(x+10,y+h-31-i*13,l,7.7)
  if mark:badge(x+6,y+h+1,mark)
 def btn(x,y,w,t,mark=None,disabled=False):
  d.add(Rect(x,y,w,23,rx=3,ry=3,fillColor=LIGHT if disabled else TEAL,strokeColor=LINE if disabled else None));text(x+9,y+8,t,7.5,'Bold',MUTED if disabled else colors.white)
  if mark:badge(x+2,y+27,mark)
 def edge(x1,y1,x2,y2,dashed=False,color=TEAL):
  d.add(Line(x1,y1,x2,y2,strokeColor=color,strokeWidth=1.4,strokeDashArray=[4,3] if dashed else None))
  import math
  a=__import__('math').atan2(y2-y1,x2-x1);b=5
  pts=[x2,y2,x2-b*math.cos(a)+3*math.sin(a),y2-b*math.sin(a)-3*math.cos(a),x2-b*math.cos(a)-3*math.sin(a),y2-b*math.sin(a)+3*math.cos(a)]
  d.add(Polygon(pts,fillColor=color,strokeColor=None))
 text(12,215,'STEERARCO  /  '+kind.upper(),9,'Bold',colors.white)
 text(CW-150,215,'ILLUSTRATIVE STATE',6.8,'Body',colors.HexColor('#BEDDE1'))
 if kind=='front':
  box(14,145,226,49,'Send current approved invoice',['Client A  ·  Contract 4  ·  Plan 2'], 'A')
  box(251,128,243,66,'Outcome: accepted; recovery pending',['Provider accepted  /  Delivery unobserved','1 unresolved recovery obligation'], 'B')
  box(14,80,226,51,'Source: local current at commit',['Invoice v7  ·  Sync age 18 seconds','Checkpoint: dispatch sequence 42'], 'C')
  box(251,58,243,58,'Approved / spent / held',['Send    1 / 1 / 0      Write   2 / 1 / 1','Request bytes charged: 1,200 / 3,600'], 'D')
  btn(14,26,63,'Start','E',True);btn(84,26,64,'Pause',disabled=True);btn(155,26,77,'Cancel');btn(251,18,106,'Change limits','F');text(370,28,'State as of seq 46',7)
 elif kind=='graph':
  box(15,155,97,37,'Read index',[]);box(132,155,97,37,'Reuse PDF',[],'A');box(132,95,97,37,'Render PDF',[])
  edge(112,173,132,173);edge(65,154,132,113,True)
  box(255,154,97,39,'Exact review',[],'C',colors.HexColor('#F0EBF7'))
  edge(229,173,255,173);badge(241,187,'B');edge(229,113,275,154,True)
  box(382,154,109,39,'Send: UNKNOWN',['Attempt 1'], 'D',colors.HexColor('#FFF0D8'));edge(352,173,382,173,True,PURPLE)
  box(15,28,214,52,'Probe: PDF v7',['Invoice binding  ·  verified digest','Source evidence and allowed fields'], 'E')
  box(283,28,207,52,'Restore private draft',['Expected v6  ·  Original snapshot v5'], 'F')
  edge(300,153,372,81,True,AMBER)
  text(16,12,'Solid: DATA  /  teal dashed: CONTROL',6.7);text(258,12,'Purple: AUTHORITY  /  amber: RECOVERY',6.7)
 elif kind=='review':
  box(14,139,236,58,'Exact destinations',['From: accounts@example.com','To: billing@example.com   CC/BCC: empty'], 'A')
  box(14,49,236,78,'Subject: Invoice A-104',['Hello Client A,','Please find the approved invoice attached.','Accounts team'], 'B')
  box(265,137,229,60,'Attachment: invoice.pdf',['Invoice v7  ·  PDF 800 bytes','SHA-256: 65ad…   [inspect exact bytes]'], 'C')
  box(265,82,229,44,'Local-current checkpoint',['Version v7  ·  last sync 18 seconds'], 'D')
  text(22,28,'1 send · up to 3 attempts · 3,600 bytes · retry until 01:00Z',7);badge(13,29,'E')
  btn(265,25,105,'Approve exact','F');btn(381,25,80,'Deny')
 elif kind=='history':
  box(14,152,168,44,'Revision 4 / Plan 2',['Historical view: immutable'], 'A')
  box(14,47,168,91,'Committed timeline',['41  reserve','42  dispatch committed','43  attempt #1 started','44  outcome unknown'], 'B')
  box(198,145,296,51,'Logical operation: invoice-send-primary',['1 send held; 1 transport attempt charged'], 'C')
  box(198,82,141,50,'Ledger before → after',['Send: (1,0,0)','           → (1,0,1)'], 'D')
  box(351,82,143,50,'Evidence',['No accepted receipt','Timeout ≠ no effect'], 'E')
  btn(198,26,127,'Reconcile status','F');btn(337,26,102,'Export audit')
 elif kind=='recovery':
  box(14,138,480,58,'Document D  /  automatic restore blocked',['Original v5   →   task write v6   →   human edit v7 (current)','Current head differs from expected v6. Human edit is preserved.'], 'A',colors.HexColor('#FFF0D8'))
  box(14,68,226,55,'Protected dependencies',['Snapshot verified  ·  key generation 3','Active pins: original bytes + key + decoder'], 'B')
  box(255,68,239,55,'Restore hold: 1 write',['Authority expires 05 Oct, 00:00Z','Ordinary retention cannot remove active pins'], 'C')
  btn(14,22,96,'Restore','D',True);btn(120,22,121,'Keep protected','E');btn(252,22,88,'Abandon');btn(351,22,117,'Review merge','F')
 elif kind=='admin':
  box(14,133,235,63,'Resend / conservative profile',['Ambiguity replay: disabled','Sending-only credential; lookup limited','Conformance report required'], 'A')
  box(263,133,231,63,'Roles and policy',['Human reviewers only','Policy epoch 12  [review diff]'], 'B');badge(486,143,'C')
  box(14,62,235,58,'Unresolved inventory',['Unknown sends: 2  ·  oldest 3 hours','Recovery: 4 active / 1 conflict'], 'D')
  box(263,62,231,58,'Retention and key dependencies',['5 pinned originals  ·  2 key generations','GC deleting: 0  ·  integrity alerts: 0'], 'E')
  btn(14,18,147,'Emergency stop','F');text(176,26,'Blocks new attempts; in-flight effects remain possible.',7.4)
 else:raise ValueError(kind)
 (P/'ui').mkdir(exist_ok=True)
 renderSVG.drawToFile(d,str(P/'ui'/f'{kind}.svg'))
 return d

class SpecDoc(BaseDocTemplate):
 def __init__(self,path):
  super().__init__(path,pagesize=A4,leftMargin=M,rightMargin=M,topMargin=55,bottomMargin=45,title='SteerArco — First Production Release Engineering Specification',author='SteerArco architecture handoff',subject='Finite-task planning, exact authority, durable execution and conditional recovery',pageCompression=1)
  self.addPageTemplates(PageTemplate('main',[Frame(M,45,CW,H-100,id='body',leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)],onPage=self.chrome))
  self.starts={};self.logical_title=''
 def chrome(self,c,doc):
  c.saveState()
  if doc.page>1:
   c.setFillColor(TEAL);c.setFont('Bold',8);c.drawString(M,H-29,'STEERARCO')
   c.setFillColor(MUTED);c.setFont('Body',7);c.drawRightString(W-M,H-29,'ENGINEERING SPECIFICATION  /  v1.1 CANDIDATE')
   c.setStrokeColor(LINE);c.line(M,H-37,W-M,H-37)
  c.setStrokeColor(LINE);c.line(M,33,W-M,33)
  c.setFillColor(MUTED);c.setFont('Body',7);c.drawString(M,20,'2 OCTOBER 2026  ·  PROPOSED DESIGN / REQUIRED RELEASE EVIDENCE')
  c.setFont('Bold',8);c.drawRightString(W-M,20,str(doc.page))
  c.restoreState()
 def afterFlowable(self,f):
  if hasattr(f,'bookmark'):
   self.canv.bookmarkPage(f.bookmark);self.canv.addOutlineEntry(f.title,f.bookmark,0,False)
   self.starts[f.bookmark]=self.page

source=(P/'SteerArco_Production_Specification.md').read_text();pages=source.split('<!-- page -->')
titles=[re.search(r'^# (.+)',x,re.M).group(1) for x in pages]
# Distinct numbered sections in table of contents, repeated trace/source pages are in PDF outline.
seen=set();entries=[]
for i,title in enumerate(titles):
 m=re.match(r'(\d+)\. (.+)',title)
 if m and m.group(1) not in seen:
  seen.add(m.group(1));entries.append((i,m.group(1),m.group(2)))
short={1:'Product scope and release levels',2:'Success, freshness and unresolved work',3:'Source inventory',4:'Critical architecture audit',5:'LabVIEW: execution concepts',6:'LabVIEW: review and diagnostics',7:'Module boundaries',8:'Deployment and threat model',9:'Shared executable representation',10:'Types, ports and exact transport',11:'Compilation and invalidation',12:'Client-invoice workflow',13:'Action contracts',14:'Evidence and partial knowledge',15:'Planning and PDDL boundary',16:'Templates and bounded search',17:'Complexity and optimization',18:'Validation and proof obligations',19:'Approvals and revocation',20:'Information flow',21:'Budget ledger and delegation',22:'Transaction protocols',23:'Identity and durable states',24:'Broker attempts and leases',25:'Email adapter qualification',26:'Receipts and reconciliation',27:'Snapshots and recovery preparation',28:'Conditional restoration',29:'Pins, cleanup and keys',30:'Database integrity',31:'API and command semantics',32:'Errors, events and projections',33:'Restart, migration and disaster',34:'Front panel',35:'Block diagram',36:'Exact review',37:'Run history',38:'Recovery workbench',39:'Administration',40:'Eight worked failure traces',41:'Workloads and performance',42:'Highest-risk experiments',43:'Requirement traceability',44:'Fault provider and tests',45:'Risks and open decisions',46:'Primary sources',47:'Release gates and status',48:'Backlog and first runnable milestone'}
def contents():
 rows=[]
 for a,b in zip(entries[:24],entries[24:]):
  row=[]
  for i,num,title in (a,b):
   row.append(Paragraph(f'<link href="#p{i:02d}" color="#007C83">{num}. {html.escape(short[int(num)])}</link> <font color="#536A79">{i+1}</font>',styles['toc']))
  rows.append(row)
 t=Table(rows,colWidths=[CW/2,CW/2],hAlign='LEFT')
 t.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),13),('TOPPADDING',(0,0),(-1,-1),1),('BOTTOMPADDING',(0,0),(-1,-1),3)]))
 return [t,Spacer(1,15)]

def table(lines):
 rows=[]
 for line in lines:
  if re.fullmatch(r'[| :\-]+',line):continue
  rows.append([x.strip() for x in line.strip().strip('|').split('|')])
 n=len(rows[0]);assert all(len(r)==n for r in rows),(n,rows)
 # Prefer ample narrative room; first columns are usually compact labels.
 if n==3:
  weights=[.235,.36,.405]
  if rows[0][0] in ['Marker','ID']:weights=[.10,.34,.56]
  if rows[0][0].startswith(('Command','Endpoint')):weights=[.33,.25,.42]
 elif n==4:
  weights=[.16,.28,.25,.31]
  if rows[0][0] in ['ID','Order']:weights=[.075,.425,.16,.34]
 elif n==5:weights=[.15,.15,.15,.2,.35]
 elif n==2 and rows[0][0]=='Record group':weights=[.22,.78]
 else:weights=[1/n]*n
 data=[[p(t,'th' if ri==0 else 'cell') for t in row] for ri,row in enumerate(rows)]
 pad=2.6 if rows[0][0].startswith('Endpoint') else 3.6
 t=Table(data,colWidths=[CW*w for w in weights],hAlign='LEFT',repeatRows=1,spaceBefore=2,spaceAfter=11)
 t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),TEAL),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.HexColor('#F1F6F7'),colors.white]),('LINEBELOW',(0,0),(-1,0),.7,TEAL),('LINEBELOW',(0,1),(-1,-1),.35,LINE),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),7),('RIGHTPADDING',(0,0),(-1,-1),7),('TOPPADDING',(0,0),(-1,-1),pad),('BOTTOMPADDING',(0,0),(-1,-1),pad)]))
 return t

story=[]
for i,section in enumerate(pages):
 if i:story.append(PageBreak())
 lines=section.strip().splitlines();j=0
 if i==0:story.append(Spacer(1,55))
 while j<len(lines):
  line=lines[j].strip()
  if not line:j+=1;continue
  if line.startswith('# '):
   f=p(line[2:],'cover' if i==0 else 'h1');f.bookmark=f'p{i:02d}';f.title=line[2:];story.append(f);j+=1
  elif line.startswith('## '):story.append(p(line[3:],'h2'));j+=1
  elif line=='<!-- contents -->':story.extend(contents());j+=1
  elif line.startswith('<!-- layout:'):
   kind=re.search(r'layout:(\w+)',line).group(1);story.extend([draw_layout(kind),Spacer(1,13)]);j+=1
  elif line.startswith('!['):j+=1
  elif re.match(r'^\d+\. ',line):story.append(p(line,'list'));j+=1
  elif line.startswith('```'):
   j+=1;code=[]
   while j<len(lines) and not lines[j].startswith('```'):code.append(lines[j]);j+=1
   # Wrap only at whitespace to keep code readable; authored pseudocode is not runnable.
   import textwrap
   out=[]
   for l in code:
    indent=len(l)-len(l.lstrip());out.extend(textwrap.wrap(l,width=101,subsequent_indent=' '*(indent+2),replace_whitespace=False,drop_whitespace=False) or [''])
   story.append(Preformatted('\n'.join(out),styles['code']));j+=1
  elif line.startswith('|'):
   group=[]
   while j<len(lines) and lines[j].strip().startswith('|'):group.append(lines[j].strip());j+=1
   story.append(table(group))
  else:
   group=[line];j+=1
   while j<len(lines) and lines[j].strip() and not lines[j].strip().startswith(('#','|','```','<!--','![')) and not re.match(r'^\d+\. ',lines[j].strip()):
    group.append(lines[j].strip());j+=1
   story.append(p(' '.join(group)))
   if i==0:story.append(Spacer(1,7))

pdf=P/'SteerArco_Production_Specification.pdf';doc=SpecDoc(str(pdf))
heights=[];current=0
for f in story:
 if isinstance(f,PageBreak):heights.append(round(current,2));current=0;continue
 current+=f.wrap(CW,H)[1]+f.getSpaceBefore()+f.getSpaceAfter()
heights.append(round(current,2))
doc.build(story)
expected={f'p{i:02d}':i+1 for i in range(len(pages))}
report={'logical_pages':len(pages),'physical_pages':doc.page,'estimated_content_heights':heights,'section_start_pages':doc.starts,'unexpected_breaks':{k:{'expected':v,'actual':doc.starts.get(k)} for k,v in expected.items() if doc.starts.get(k)!=v}}
(P/'tests/pdf_build_report.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))

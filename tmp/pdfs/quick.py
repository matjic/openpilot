from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics as fm
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.colors import HexColor as C
from pathlib import Path
import re,html
for f,s in [('A',''),('B',' Bold')]:fm.registerFont(TTFont(f,'/System/Library/Fonts/Supplemental/Arial'+s+'.ttf'))
fm.registerFontFamily('A',normal='A',bold='B')
a=['']+Path('tools/car_porting/subaru_outback_field_tests.md').read_text().splitlines()
Path("output/pdf").mkdir(parents=True, exist_ok=True)
c=Canvas('output/pdf/outback-quick-guide.pdf',pagesize=(612,792))
c.setTitle("2022 Outback | Quick recording guide")
ink='#192F44';teal='#006D69';pale='#E6F4F1';gray='#516578'
def label(x,y,t,size=10,col=teal,f='B'):
 c.setFillColor(C(col));c.setFont(f,size);c.drawString(x,y,t)
def rule(y,x=44,w=524):
 c.setStrokeColor(C('#B4C7CE'));c.setLineWidth(.65);c.line(x,y,x+w,y)
def page(n,t):
 global y
 if n>1: print(y);c.showPage()
 c.bookmarkPage(str(n));c.addOutlineEntry(t,str(n))
 label(44,748,'2022 SUBARU OUTBACK     /     COMMA FOUR',10)
 label(485,748,'FIELD NOTES' if n<5 else 'LOG REVIEW',10)
 label(44,703,t,27,ink);rule(682);rule(46)
 label(44,27,'Outback observation checklist',9,gray);label(538,27,f'{n}  /  7',9)
 y=667
def para(t,size=11.5,x=44,w=524,gap=12,box=False):
 global y
 if box:x+=12;w-=24
 t=html.escape(t.replace('—','-').replace('–','-').replace('`',''))
 t=re.sub(r'\*\*(.*?)\*\*',r'<b>\1</b>',t)
 def link(m):
  name,url=m.groups()
  if url.startswith('https'):return f'<a href="{url}" color="{teal}"><u>{name}</u></a>'
  if name=='copy instructions':return '<a href="#5" color="#006D69"><u>copy instructions on page 5</u></a>'
  return name
 t=re.sub(r'\[(.*?)\]\((.*?)\)',link,t)
 p=Paragraph(t,ParagraphStyle('p',fontName='A',fontSize=size,leading=size*1.33,textColor=C(ink)))
 h=p.wrap(w,800)[1]
 if box:
  c.setFillColor(C(pale));c.rect(44,y-h-22,524,h+22,fill=1,stroke=0);y-=11
 p.drawOn(c,x,y-h);y-=h+gap+11*box
label(44,750,'2022 SUBARU OUTBACK     /     COMMA FOUR',10)
label(44,708,'What to record while parked',27,ink)
y=690
para('**No writing needed.** Take one short video of the dashboard while parked. Say what you press and what changes, even if the answer is “nothing.”',13,box=True,gap=18)
def step(n,title,body,example=None):
 global y
 label(44,y-14,n,14);label(80,y-14,title,15,ink);y-=21
 para(body,12.3,80,488,5)
 if example:para('**Example**   “'+example+'”',12,80,488,5)
 y-=6;rule(y);y-=10
step('01','Get ready','Park on level ground in a safe, open spot. Select P and secure the car with the parking brake. Check that the comma four is recording. If it’s asleep, skip this session. Stay in Park. Stop if a warning appears or a control acts unexpectedly.')
step('02','Start the video','Prop up your phone or have a passenger film the instrument cluster. Say the local time and whether Auto Vehicle Hold (AVH) is on, off or unclear. Pause a few seconds between actions.')
step('03','Capture one normal parking brake change','With cruise Main off, film the light before and after applying or releasing the parking brake during normal use. Skip this if it’s already set and you’re leaving it on. Keep your foot firmly on the brake during release. Don’t cycle the switch for the video. Finish with the parking brake applied.','Main is off. I just applied the parking brake. The red light came on.')
step('04','Watch the lane icon as you change Main','With the parking brake applied, switch cruise Main on, wait a few seconds, then switch it off. Leave Lane Centering alone. Say what the lane icon does.')
step('05','Tap Lane Centering once','If available in Park, turn Main back on and leave cruise speed unset. Wait for the display to settle. Tap Lane Centering once and wait. A missed tap is useful too.','One tap now. The icon stayed off.')
print(y)
label(44,y-14,'Before driving',15,teal);y-=22
para('Stop the video and put the phone away. Drive normally. No special maneuvers or notes are needed. Once parked, save the video and the full **rlog.zst** files for the matching trip. Keep them private.',12.3)
print(y)
c.save()

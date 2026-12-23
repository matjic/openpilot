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
c=Canvas('output/pdf/outback-field-guide.pdf',pagesize=(612,792))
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
def page(n,title,intro):
 global y
 if n==2:c.showPage()
 label(44,754,'2022 SUBARU OUTBACK     /     COMMA FOUR',10)
 label(508,754,'0%d   /   02'%n,10)
 label(44,714,title,26,ink)
 y=695
 para(intro,11.8,box=True,gap=14)
def step(n,title,body):
 global y
 label(44,y-13,n,13);label(82,y-13,title,14,ink);y-=19
 para(body,11.5,82,486,9)
 rule(y);y-=9
def end(title,t):
 global y
 label(44,y-13,title,13);y-=19
 para(t,11.2,gap=0)
 print(y)
page(1,'Parked  /  Say what you see','**No phone needed if you can hear your voice in a comma test clip.** Check Settings > Device > Record & Upload Mic Audio. This option also uploads audio. If sound is off or unverified, use your phone to film the dash with sound while parked. A phone video also helps if you want a visual record of the lights.')
para('**Get ready**   Park on level ground in a safe, open spot. Select P, apply the parking brake and stay in Park. If the comma isn’t recording, skip this session. Stop for warnings or unexpected behavior.',11.3,gap=7)
para('**Say the date, time and time zone.** Describe each action and what the dash and comma show before and after. Pause a few seconds between actions. “No change” is useful.',11.3,gap=10)
step('P1','Brake pedal only','With cruise Main off and the parking brake applied, leave its switch alone. With the car secured, narrate a normal brake pedal press and release. Say whether the parking brake light changed and whether Auto Vehicle Hold (AVH) is enabled.')
step('P2','Parking brake light during normal use','With Main off, capture one ordinary application or release when it comes up. Say what the switch, pedal and AVH are doing. Describe the light before and after, including any flashing. **Keep the pedal firmly pressed during release.** Don’t cycle the switch. If already applied, save this for another session. Finish with the parking brake on. If Main is already on during another session, say so.')
step('P3','Cruise Main only  /  off, on, off','Keep the parking brake on. Leave Lane Centering alone. Pause at each Main state. Say whether adaptive cruise (ACC) is set, whether the lane icon returns by itself and what the comma steering display shows.')
step('P4','Lane Centering  /  one tap at a time','Turn Main on, leave ACC unset and wait. Say the lane icon color and comma status. Tap once, wait and report any delay or change on each display. If the icon changed and Park allows it, try one separate tap from that new state. If nothing happened, don’t retry to fix it.')
step('P5','Auto Vehicle Hold  /  check the indicator','Say “AVH enabled,” “disabled” or “unavailable.” Only call it actively holding if you see the operating indicator. Otherwise say “holding unknown.”')
end('Example audio','“Main on, cruise unset. Lane icon off. One tap now … still off. Comma unchanged.”')
y-=10
para('**Before moving**   If you used a phone, stop filming and stow it. Leave the comma recording.',11.2)
page(2,'Ordinary trips  /  What to save','**Driving alone?** Let the comma record automatically. Review after parking. Only a passenger should film or narrate on the road. Skip anything that doesn’t happen naturally. Never try to trigger a warning, intervention or hold timeout.')
para('**What the logs show**   Speed, brake signals, cruise buttons and lane display changes. A passenger’s video can confirm actual lane taps and which hold light was on. Without that evidence, some events may remain unclear.',11.3)
step('D1','A continuous trip with some highway driving','Keep the full drive, including acceleration, steady travel and slowing down. Several minutes above about 45 mph would fill a gap in the logs if that happens normally within local limits. No need to aim for a speed.')
step('D2','Several everyday stops and starts','Keep normal stops and departures. A passenger can say which involved the brake pedal, AVH or EyeSight HOLD. If you can’t tell, leave the stop type unknown.')
step('D3','What held the car still?','If seen, distinguish **pedal only**, **AVH actively holding with ACC off** and **factory ACC HOLD**. A passenger can call out the lights, any parking brake change and how the hold ended. Never release the brake to test whether the car stays still.')
step('D4','Routine cruise changes','Keep any SET/- or RES/+ taps and holds, cancellations and re-engagements. If visible, a passenger can say the units, set speed before and after, and whether ACC was active, resuming or in HOLD. Resuming differs from raising an active set speed.')
step('D5','A missed, doubled or reversed lane action','Keep the logs before and after. Once parked, use the same recording method to describe the time, intended action, tap count, recent Main changes, dash icon, comma status and alerts. Don’t try to repeat the event in traffic.')
end('After parking  /  Keep these together','**Save consecutive full-rate rlog.zst files** for the route, including surrounding segments. With mic recording enabled, these include audio. Save matching **qcamera.ts** files for video playback. Keep any optional phone clips with the logs. Preserve original names and keep files private.')
y-=9
para('**Once per setup**   Read aloud the software branch and commit, units, MADS, Main engagement, unified engagement and brake behavior settings if visible. Leave them unchanged. Keep the route ID and segment range with the files.',11.2,gap=0)
print(y)
c.save()

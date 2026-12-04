import jinja2,base64,re
T='/home/daytona/sysai/app/templates';S='/home/daytona/sysai/app/static'
live=open('live.html').read()
how=re.search(r'<section class="l-how".*?</section>',live,re.S).group(0)
foot='<footer class="l-foot legal-foot"><div class="lf-main"><span>© 2026 SYSAI</span><span class="lf-req">Schneider · Haiwell · Weintek · ONI</span></div><span class="lf-links"><a href="/privacy">Политика обработки персональных данных</a><a href="/legal">Реквизиты и контакты</a></span></footer>'
def fonts(css):
  def r(m):
    p=S+'/fonts/'+m.group(1); return 'url(data:font/woff2;base64,'+base64.b64encode(open(p,'rb').read()).decode()+')'
  return re.sub(r'url\(/static/fonts/([^)]+)\)',r,css)
css_all=fonts(open(S+'/style.css').read()+'\n'+open(S+'/landing.css').read())
css_all=re.sub(r'@font-face\{[^}]*(inter|source-serif|jetbrains)[^}]*\}','',css_all)
env=jinja2.Environment(loader=jinja2.FileSystemLoader([ 'tpl',T]),autoescape=False)
out=env.get_template('new.html').render(css_all=css_all,css_new=open('tpl/new.css').read(),how_section=how,footer=foot,js_live=open(S+'/landing.js').read(),js_new=open('tpl/new.js').read())
open('index.html','w').write(out); print(len(out))

# ---- v9: logo marquee + icon paths for the hero ----
import json,io
from PIL import Image
LG='logos/'
def si(n):
  s=open(LG+n+'.svg').read(); return re.search(r' d="([^"]+)"',s).group(1)
def fav(f):
  im=Image.open(LG+f).convert('RGBA').resize((48,48),Image.LANCZOS); b=io.BytesIO(); im.save(b,'PNG'); return 'data:image/png;base64,'+base64.b64encode(b.getvalue()).decode()
ITEMS=[('Machine Expert','f','fav_se.com.png'),('Weintek EasyBuilder Pro','t','W'),('CODESYS','f','fav_codesys.com.png'),('Haiwell Happy','f','fav_haiwell.com.png'),
 ('Modbus TCP','f','fav_modbus.org.png'),('Hermes Agent','f','fav_hermes-agent.nousresearch.com.png'),('OpenClaw','f','fav_openclaw.ai.png'),('Telegram','s','telegram'),
 ('Bitrix24','f','fav_bitrix24.ru.png'),('TicNote','f','fav_ticnote.com.png'),('OpenRouter','s','openrouter'),('Claude','s','claude'),('OpenAI','s','openai'),
 ('Gemini','s','googlegemini'),('DeepSeek','s','deepseek'),('Qwen','s','qwen'),('Mistral','s','mistralai'),('Cursor','s','cursor'),('GitHub','s','github'),
 ('PostgreSQL','s','postgresql'),('Redis','s','redis'),('Docker','s','docker'),('FastAPI','s','fastapi'),('Python','s','python'),('ElevenLabs','s','elevenlabs'),('Yandex','s','yandex')]
def item(lab,k,src):
  if k=='s': ic=f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="{si(src)}"/></svg>'
  elif k=='f': ic=f'<img src="{fav(src)}" alt="" width="20" height="20">'
  else: ic=f'<b class="n-mq-t" aria-hidden="true">{src}</b>'
  return f'<span class="n-mq"><i class="n-mq-ic k{k}">{ic}</i>{lab}</span>'
row=''.join(item(*x) for x in ITEMS)
row2=row.replace('<span class="n-mq">','<span class="n-mq" aria-hidden="true">')
marquee='<div>'+row+row2+'</div>'
icons={n:si(n) for n in ['telegram','openai','claude','googlegemini','github','deepseek']}
import base64
icons_js='window.SYSAI_ICONS='+json.dumps(icons)+';window.SYSAI_SCHEME="data:image/webp;base64,'+base64.b64encode(open('scheme.webp','rb').read()).decode()+'";'
out=env.get_template('new.html').render(css_all=css_all,css_new=open('tpl/new.css').read(),how_section=how,footer=foot,js_live=open(S+'/landing.js').read(),js_new=open('tpl/new.js').read(),marquee=marquee,icons_js=icons_js)
open('index.html','w').write(out); print('v16',len(out))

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

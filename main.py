from __future__ import annotations
import os, sqlite3, json, re, base64, smtplib, ssl, csv, io, socket, ipaddress, imaplib, email, time, threading, asyncio
from datetime import datetime, date
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse, quote_plus

import requests
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent
DATA = BASE / 'data'
DATA.mkdir(exist_ok=True)
DB_PATH = DATA / 'client_acquisition.db'
load_dotenv(BASE / '.env')

app = FastAPI(title='BARLYX CLIENT TOOL', version='2.2.0', description='Local-first client prospecting, SEO intelligence and audit workspace')
app.mount('/static', StaticFiles(directory=str(BASE / 'static')), name='static')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS leads (
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, industry TEXT DEFAULT '', country TEXT DEFAULT '', website TEXT DEFAULT '',
 instagram TEXT DEFAULT '', email TEXT DEFAULT '', source_query TEXT DEFAULT '', source_url TEXT DEFAULT '', status TEXT DEFAULT 'New',
 priority TEXT DEFAULT 'Unscored', score INTEGER DEFAULT 0, notes TEXT DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audits (
 id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER NOT NULL, audit_type TEXT NOT NULL, score INTEGER DEFAULT 0,
 result_json TEXT NOT NULL, report_path TEXT DEFAULT '', created_at TEXT NOT NULL,
 FOREIGN KEY(lead_id) REFERENCES leads(id)
);
CREATE TABLE IF NOT EXISTS proposals (
 id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER NOT NULL, subject TEXT DEFAULT '', body TEXT NOT NULL,
 status TEXT DEFAULT 'Draft', sent_at TEXT DEFAULT '', created_at TEXT NOT NULL,
 FOREIGN KEY(lead_id) REFERENCES leads(id)
);
CREATE TABLE IF NOT EXISTS meetings (
 id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER NOT NULL, title TEXT DEFAULT 'Discovery call', meeting_at TEXT NOT NULL,
 notes TEXT DEFAULT '', status TEXT DEFAULT 'Scheduled', created_at TEXT NOT NULL,
 FOREIGN KEY(lead_id) REFERENCES leads(id)
);
CREATE TABLE IF NOT EXISTS activity (
 id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS suppression (
 email TEXT PRIMARY KEY COLLATE NOCASE, reason TEXT DEFAULT 'Opt-out', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inbox_events (id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT, subject TEXT, body TEXT, lead_id INTEGER, event_type TEXT, created_at TEXT NOT NULL, seen INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS automation_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, keyword TEXT, status TEXT, details TEXT, created_at TEXT NOT NULL);
'''

def conn():
    c=sqlite3.connect(DB_PATH); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c

def now(): return datetime.now().astimezone().isoformat(timespec='seconds')
def log(kind, message):
    with conn() as c: c.execute('INSERT INTO activity(kind,message,created_at) VALUES(?,?,?)',(kind,message,now()))
def rows(sql,args=()):
    with conn() as c: return [dict(x) for x in c.execute(sql,args).fetchall()]
def row(sql,args=()):
    with conn() as c:
        x=c.execute(sql,args).fetchone(); return dict(x) if x else None

def init_db():
    with conn() as c: c.executescript(SCHEMA)
init_db()

def refresh_score(lead_id):
    lead = row('SELECT * FROM leads WHERE id=?', (lead_id,))
    if not lead: return
    score = (20 if lead['website'] else 0) + (20 if lead['email'] else 0) + (10 if lead['instagram'] else 0) + (10 if lead['industry'] else 0) + (5 if lead['country'] else 0)
    audits = rows('SELECT score FROM audits WHERE lead_id=?', (lead_id,))
    if audits: score += min(30, int(sum(x['score'] for x in audits) / len(audits) * 3))
    score = min(100, score)
    priority = 'High' if score >= 70 else 'Medium' if score >= 40 else 'Low'
    with conn() as c: c.execute('UPDATE leads SET score=?,priority=? WHERE id=?', (score, priority, lead_id))

def validate_public_url(url):
    parsed=urlparse(url)
    if parsed.scheme not in ('http','https') or not parsed.hostname:
        raise ValueError('Invalid website URL')
    try:
        addresses={x[4][0] for x in socket.getaddrinfo(parsed.hostname,None)}
    except socket.gaierror:
        raise ValueError('Website host could not be resolved')
    if not addresses or any(not ipaddress.ip_address(addr).is_global for addr in addresses):
        raise ValueError('Private/local website addresses are blocked')
    return parsed


class LeadIn(BaseModel):
 name: str = Field(min_length=1, max_length=200)
 industry: str = ''; country: str = ''; website: str = ''; instagram: str = ''; email: str = ''
 source_query: str = ''; source_url: str = ''; notes: str = ''
class StatusIn(BaseModel): status: str
class SearchIn(BaseModel): niche: str; country_domain: str = '.ae'; country_name: str = 'UAE'; limit: int = 20; provider: str = 'tavily'
class WebsiteIn(BaseModel): website: str
class ProposalIn(BaseModel): lead_id: int; subject: str = ''; body: str
class MeetingIn(BaseModel): lead_id: int; title: str = 'Discovery call'; meeting_at: str; notes: str = ''
class SendIn(BaseModel): proposal_id: int
class AutoRunIn(BaseModel): niche: str = Field(min_length=2, max_length=100); country: str = 'India'; limit: int = Field(default=10, ge=1, le=25)
class KeywordResearchIn(BaseModel): keywords: list[str] = Field(min_length=1, max_length=100); country: str = 'in'; currency: str = 'inr'

@app.get('/', response_class=HTMLResponse)
def home(): return FileResponse(BASE/'static'/'index.html')

@app.get('/api/health')
def health():
 return {'ok':True,'app':'BARLYX CLIENT TOOL','version':'2.2.0','ai_configured':bool(os.getenv('OPENAI_API_KEY') or os.getenv('GEMINI_API_KEY')),'ai_provider':'OpenAI' if os.getenv('OPENAI_API_KEY') else ('Gemini' if os.getenv('GEMINI_API_KEY') else 'Not configured'),'search_configured':bool(os.getenv('TAVILY_API_KEY', '').strip()),'google_scraper_configured':bool(os.getenv('GOOGLE_CSE_API_KEY','').strip() and os.getenv('GOOGLE_CSE_ID','').strip()),'keywords_everywhere_configured':bool(os.getenv('KEYWORDS_EVERYWHERE_API_KEY', '').strip()),'smtp_configured':bool(os.getenv('SMTP_HOST') and os.getenv('SMTP_USER') and os.getenv('SMTP_PASSWORD')),'instagram_capture_available':__import__('importlib').util.find_spec('playwright') is not None,'imap_configured':bool(os.getenv('IMAP_HOST') and os.getenv('IMAP_USER') and os.getenv('IMAP_PASSWORD')),'auto_send_enabled':os.getenv('AUTO_SEND_EMAIL','false').lower()=='true'}

@app.get('/api/leads')
def get_leads(q: str = '', status: str = ''):
 sql='SELECT * FROM leads WHERE 1=1'; args=[]
 if q:
  sql += ' AND (name LIKE ? OR industry LIKE ? OR country LIKE ? OR website LIKE ? OR instagram LIKE ?)'; args += [f'%{q}%']*5
 if status: sql+=' AND status=?'; args.append(status)
 sql+=' ORDER BY created_at DESC'
 return rows(sql,args)

@app.post('/api/leads')
def add_lead(data: LeadIn):
 stamp=now()
 if data.website or data.instagram:
  duplicate=row("SELECT id FROM leads WHERE (website=? AND website!='') OR (instagram=? AND instagram!='') LIMIT 1",(data.website,data.instagram))
  if duplicate: raise HTTPException(409,'This website or Instagram profile is already saved as a lead.')
 try:
  with conn() as c:
   cur=c.execute('''INSERT INTO leads(name,industry,country,website,instagram,email,source_query,source_url,notes,created_at,updated_at)
    VALUES(?,?,?,?,?,?,?,?,?,?,?)''',(data.name,data.industry,data.country,data.website,data.instagram,data.email,data.source_query,data.source_url,data.notes,stamp,stamp))
   lid=cur.lastrowid
 except sqlite3.IntegrityError:
  raise HTTPException(409,'A lead with this website/Instagram combination already exists.')
 log('lead',f'Added lead: {data.name}')
 refresh_score(lid)
 return row('SELECT * FROM leads WHERE id=?',(lid,))

@app.patch('/api/leads/{lead_id}/status')
def update_status(lead_id:int,data:StatusIn):
 allowed={'New','Researching','Qualified','Proposal Drafted','Proposal Sent','Meeting Booked','Won','Lost'}
 if data.status not in allowed: raise HTTPException(400,'Invalid status')
 with conn() as c: cur=c.execute('UPDATE leads SET status=?,updated_at=? WHERE id=?',(data.status,now(),lead_id))
 if not cur.rowcount: raise HTTPException(404,'Lead not found')
 log('status',f'Lead #{lead_id} moved to {data.status}')
 return {'ok':True}

@app.delete('/api/leads/{lead_id}')
def delete_lead(lead_id:int):
 with conn() as c:
  c.execute('DELETE FROM audits WHERE lead_id=?',(lead_id,)); c.execute('DELETE FROM proposals WHERE lead_id=?',(lead_id,)); c.execute('DELETE FROM meetings WHERE lead_id=?',(lead_id,)); cur=c.execute('DELETE FROM leads WHERE id=?',(lead_id,))
 if not cur.rowcount: raise HTTPException(404,'Lead not found')
 log('lead',f'Deleted lead #{lead_id}'); return {'ok':True}

def _is_business_website_result(url, title='', snippet=''):
    """Reject obvious editorial, directory, social and article URLs from lead discovery."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or '').lower().removeprefix('www.')
        path = (parsed.path or '').lower()
        if parsed.scheme not in ('http', 'https') or not host or '.' not in host:
            return False
        blocked_hosts = (
            'instagram.com', 'facebook.com', 'linkedin.com', 'youtube.com', 'tiktok.com',
            'pinterest.com', 'wikipedia.org', 'medium.com', 'blogspot.com', 'wordpress.com',
            'substack.com', 'reddit.com', 'quora.com', 'crunchbase.com', 'yelp.com',
            'justdial.com', 'yellowpages.com'
        )
        if any(host == h or host.endswith('.' + h) for h in blocked_hosts):
            return False
        blocked_path = re.search(r'/(blog|news|article|articles|press|media|insights|resources|category|categories|tag|author|review|reviews|top-|best-)(/|[-_]|$)', path)
        if blocked_path:
            return False
        text = f'{title} {snippet}'.lower()
        editorial_terms = ('top 10 ', 'best companies', 'industry news', 'latest news', 'press release',
                           'how to choose', 'what is ', 'buyer guide', 'buying guide', 'blog post')
        if any(term in text for term in editorial_terms) and path not in ('', '/'):
            return False
        return True
    except Exception:
        return False

def _google_cse_search(q, limit=10):
    """Google Programmable Search JSON API; requires user-owned API key and search engine ID."""
    key = os.getenv('GOOGLE_CSE_API_KEY', '').strip()
    cx = os.getenv('GOOGLE_CSE_ID', '').strip()
    if not key or not cx:
        raise HTTPException(503, 'Google Scraper is not configured. Add GOOGLE_CSE_API_KEY and GOOGLE_CSE_ID to .env, then restart BARLYX.')
    try:
        response = requests.get('https://www.googleapis.com/customsearch/v1', params={
            'key': key, 'cx': cx, 'q': q, 'num': min(max(int(limit), 1), 10)
        }, timeout=20)
        if response.status_code == 403:
            raise HTTPException(503, 'Google Custom Search rejected the request. Check API access, billing and search-engine settings.')
        response.raise_for_status()
        payload = response.json()
        return [{'link': x.get('link',''), 'title': x.get('title',''), 'snippet': x.get('snippet','')} for x in payload.get('items', [])]
    except HTTPException:
        raise
    except requests.RequestException as exc:
        raise HTTPException(502, f'Google Search request failed: {type(exc).__name__}')

@app.post('/api/search/query')
def make_search_queries(data: SearchIn):
    niche = data.niche.strip()
    domain = data.country_domain.strip() or ''
    country = data.country_name.strip()
    if not niche:
        raise HTTPException(400, 'Enter a niche')
    if data.provider not in ('google', 'tavily'):
        raise HTTPException(400, 'Choose Google or Tavily search.')
    queries = [
        f'site:{domain} inurl:about {niche}' if domain else f'{niche} about official business',
        f'site:{domain} {niche} brand' if domain else f'{niche} brand official website',
        f'site:instagram.com {niche} {country}',
        f'{niche} companies {country} official website',
        f'{niche} brands {country} contact'
    ]
    results = []
    per_query = min(max(data.limit // len(queries), 1), 10)
    for q in queries:
        try:
            items = _google_cse_search(q, per_query) if data.provider == 'google' else _tavily_search(q, per_query, country)
            for item in items:
                url = item.get('link', '')
                host = urlparse(url).netloc.lower()
                if _is_business_website_result(url, item.get('title', ''), item.get('snippet', '')):
                    results.append({'title': item.get('title', ''), 'url': url, 'snippet': item.get('snippet', ''), 'domain': host, 'query': q})
        except HTTPException:
            raise
        except Exception as exc:
            log('error', f'{data.provider.title()} search failed: {type(exc).__name__}')
    unique = {x['url']: x for x in results if x['url']}
    log('search', f'Generated {len(queries)} {data.provider.title()} queries for {niche}; returned {len(unique)} results')
    return {'queries': queries, 'results': list(unique.values())[:data.limit], 'mode': f'{data.provider}_api'}

@app.post('/api/seo/keywords')
def keywords_everywhere_data(data: KeywordResearchIn):
    """Fetch keyword metrics only when the user explicitly runs SEO research."""
    key = os.getenv('KEYWORDS_EVERYWHERE_API_KEY', '').strip()
    if not key:
        raise HTTPException(503, 'Add KEYWORDS_EVERYWHERE_API_KEY to your local .env file, then restart BARLYX.')
    keywords = list(dict.fromkeys(k.strip() for k in data.keywords if k and k.strip()))[:100]
    if not keywords:
        raise HTTPException(400, 'Enter at least one keyword.')
    country = (data.country or 'in').strip().lower()[:2]
    currency = (data.currency or 'inr').strip().lower()[:3]
    payload = [('dataSource', 'gkp'), ('country', country), ('currency', currency)]
    payload.extend(('kw[]', keyword) for keyword in keywords)
    try:
        response = requests.post(
            'https://api.keywordseverywhere.com/v1/get_keyword_data',
            headers={'Authorization': f'Bearer {key}', 'Accept': 'application/json'},
            data=payload,
            timeout=45
        )
        if response.status_code in (401, 403):
            raise HTTPException(502, 'Keywords Everywhere rejected the API key. Check it in your local .env file.')
        response.raise_for_status()
        result = response.json()
        log('seo', f'Keywords Everywhere returned {len(result.get("data", []))} keyword records')
        return result
    except HTTPException:
        raise
    except requests.RequestException as exc:
        log('error', f'Keywords Everywhere request failed: {type(exc).__name__}')
        raise HTTPException(502, 'Keywords Everywhere request failed. Check your connection and API account.')

async def call_ai(system_prompt, user_content, image_data=None):
    openai_key = os.getenv('OPENAI_API_KEY', '').strip()
    gemini_key = os.getenv('GEMINI_API_KEY', '').strip()
    if openai_key:
        model = os.getenv('OPENAI_MODEL', 'gpt-4.1-mini')
        content = [{'type':'text','text':user_content}]
        if image_data: content.append({'type':'image_url','image_url':{'url':image_data}})
        try:
            r=requests.post('https://api.openai.com/v1/chat/completions',headers={'Authorization':f'Bearer {openai_key}','Content-Type':'application/json'},json={'model':model,'temperature':0.2,'response_format':{'type':'json_object'},'messages':[{'role':'system','content':system_prompt},{'role':'user','content':content}]},timeout=90)
            r.raise_for_status(); return json.loads(r.json()['choices'][0]['message']['content'])
        except requests.RequestException as e: raise HTTPException(502,f'OpenAI request failed: {e}')
        except (ValueError,KeyError,IndexError): raise HTTPException(502,'OpenAI returned an unreadable response')
    if gemini_key:
        model=os.getenv('GEMINI_MODEL','gemini-3.8-flash')
        parts=[{'text':system_prompt+'\n\n'+user_content}]
        if image_data:
            try:
                header, encoded = image_data.split(',',1)
                mime = header.split(';')[0].replace('data:','')
                parts.append({'inline_data':{'mime_type':mime,'data':encoded}})
            except ValueError: raise HTTPException(400,'Invalid image data')
        try:
            r=requests.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',params={'key':gemini_key},json={'contents':[{'role':'user','parts':parts}],'generationConfig':{'temperature':0.2,'responseMimeType':'application/json'}},timeout=90)
            r.raise_for_status(); raw=''.join(x.get('text','') for x in r.json()['candidates'][0]['content']['parts']); return json.loads(raw)
        except requests.RequestException as e: raise HTTPException(502,f'Gemini request failed: {e}')
        except (ValueError,KeyError,IndexError): raise HTTPException(502,'Gemini returned an unreadable response')
    raise HTTPException(503,'AI is not configured. Add OPENAI_API_KEY or GEMINI_API_KEY to .env.')

@app.post('/api/audit/instagram/{lead_id}')
async def instagram_audit(lead_id:int, screenshot:UploadFile=File(...)):
 lead=row('SELECT * FROM leads WHERE id=?',(lead_id,))
 if not lead: raise HTTPException(404,'Lead not found')
 if not screenshot.content_type or not screenshot.content_type.startswith('image/'): raise HTTPException(400,'Upload an Instagram profile screenshot image.')
 raw=await screenshot.read()
 if len(raw)>12*1024*1024: raise HTTPException(413,'Image must be under 12 MB')
 mime=screenshot.content_type; b64=base64.b64encode(raw).decode(); img=f'data:{mime};base64,{b64}'
 system='You are an expert Instagram Profile Auditor and Personal Branding Strategist. Use only visible evidence. Never invent account handles, metrics, links, achievements, email addresses, or enabled settings. If screenshot lacks details mark unverified. If screenshot is not clearly an Instagram profile, state that. Return valid JSON only.'
 prompt='Audit this Instagram profile screenshot for business '+lead['name']+' in '+(lead['industry'] or 'unspecified industry')+'. Output JSON keys: profile_score (0-10), top_3_fixes (array), bio_contact (object with keep/change/add and ready_bio_if_needed), highlights (object keep/rename/update/remove/add/final_order max 8), pinned_reels (array exactly up to 3 with reasoning), design (array), score_breakdown (object clarity,bio,highlights,credibility,contact,pinned_content each 0-10), action_plan (today max 3,later max 3), unverified (array), evidence_notes (array). Be concise and practical. Follow privacy: suggest a dedicated public business email only, never a private personal email.'
 result=await call_ai(system,prompt,img)
 with conn() as c: cur=c.execute('INSERT INTO audits(lead_id,audit_type,score,result_json,created_at) VALUES(?,?,?,?,?)',(lead_id,'Instagram',int(result.get('profile_score',0)),json.dumps(result),now())); aid=cur.lastrowid
 log('audit',f'Instagram audit completed for {lead["name"]}')
 refresh_score(lead_id)
 return {'audit_id':aid,'lead':lead['name'],'result':result}

@app.post('/api/audit/website/{lead_id}')
async def website_audit(lead_id:int):
 lead=row('SELECT * FROM leads WHERE id=?',(lead_id,))
 if not lead: raise HTTPException(404,'Lead not found')
 if not lead['website']: raise HTTPException(400,'Add a website URL to this lead first.')
 url=lead['website'] if lead['website'].startswith('http') else 'https://'+lead['website']
 try:
  validate_public_url(url)
  resp=requests.get(url,headers={'User-Agent':'ClientAcquisitionAI/2.0 (website audit)'},timeout=18,allow_redirects=False)
  if 300 <= resp.status_code < 400:
   redirect=resp.headers.get('Location','')
   if not redirect: raise ValueError('Website returned an invalid redirect')
   from urllib.parse import urljoin
   url=urljoin(url,redirect); validate_public_url(url)
   resp=requests.get(url,headers={'User-Agent':'ClientAcquisitionAI/2.0 (website audit)'},timeout=18,allow_redirects=False)
  resp.raise_for_status()
  soup=BeautifulSoup(resp.text[:1500000],'html.parser')
  for x in soup(['script','style','noscript','svg']): x.decompose()
  title=soup.title.get_text(' ',strip=True) if soup.title else ''
  desc=soup.find('meta',attrs={'name':'description'}); description=desc.get('content','') if desc else ''
  headings=[x.get_text(' ',strip=True)[:180] for x in soup.find_all(['h1','h2'])[:20]]
  links=[{'text':a.get_text(' ',strip=True)[:80],'href':a.get('href','')} for a in soup.find_all('a',href=True)[:60]]
  text=' '.join(soup.stripped_strings)[:10000]
  evidence={'url':url,'http_status':resp.status_code,'title':title,'meta_description':description,'headings':headings,'links':links,'page_text':text}
 except Exception as e: raise HTTPException(400,f'Could not inspect website: {type(e).__name__}: {e}')
 system='You are a practical website conversion and brand auditor. Use only supplied page evidence. Do not claim to have visually inspected layout, mobile responsiveness, speed, analytics or forms unless evidence supports it. Return valid JSON only.'
 prompt='Audit website for '+lead['name']+'. Evidence: '+json.dumps(evidence)[:16000]+'. Return JSON keys: website_score (0-10), observed_strengths, issues (array of objects with issue,evidence,impact,priority), recommended_fixes (array with fix,why,service_fit), conversion_opportunities, unverified, suggested_services. Keep concise and distinguish observed facts from things that require manual visual testing.'
 result=await call_ai(system,prompt)
 with conn() as c: cur=c.execute('INSERT INTO audits(lead_id,audit_type,score,result_json,created_at) VALUES(?,?,?,?,?)',(lead_id,'Website',int(result.get('website_score',0)),json.dumps(result),now())); aid=cur.lastrowid
 log('audit',f'Website audit completed for {lead["name"]}')
 refresh_score(lead_id)
 return {'audit_id':aid,'lead':lead['name'],'result':result,'evidence':{k:v for k,v in evidence.items() if k!='page_text'}}

@app.get('/api/audits')
def get_audits():
 return rows('SELECT audits.*,leads.name AS lead_name FROM audits JOIN leads ON leads.id=audits.lead_id ORDER BY audits.created_at DESC')

@app.post('/api/proposals')
def create_proposal(data:ProposalIn):
 lead=row('SELECT * FROM leads WHERE id=?',(data.lead_id,))
 if not lead: raise HTTPException(404,'Lead not found')
 stamp=now()
 with conn() as c: cur=c.execute('INSERT INTO proposals(lead_id,subject,body,created_at) VALUES(?,?,?,?)',(data.lead_id,data.subject or f'Creative growth opportunities for {lead["name"]}',data.body,stamp)); pid=cur.lastrowid
 with conn() as c: c.execute("UPDATE leads SET status='Proposal Drafted',updated_at=? WHERE id=?",(stamp,data.lead_id))
 log('proposal',f'Proposal draft created for {lead["name"]}')
 return row('SELECT * FROM proposals WHERE id=?',(pid,))

@app.post('/api/proposals/generate/{lead_id}')
async def generate_proposal(lead_id:int):
 lead=row('SELECT * FROM leads WHERE id=?',(lead_id,))
 if not lead: raise HTTPException(404,'Lead not found')
 audits=rows('SELECT audit_type,result_json FROM audits WHERE lead_id=? ORDER BY created_at DESC',(lead_id,))
 if not audits: raise HTTPException(400,'Run at least one audit before generating a tailored proposal.')
 system='You are a senior creative services consultant. Draft a concise, personalized proposal based only on supplied facts. Do not invent case studies, prices, guarantees, portfolio links, or client results. Return JSON only.'
 prompt='Create a proposal for '+json.dumps(lead)+' using these audit findings: '+json.dumps(audits)[:18000]+'. Return JSON keys subject,body. Include observed opportunity, proposed scope, expected business benefit phrased cautiously, next step. Leave pricing as [ADD PRICING] and portfolio as [ADD PORTFOLIO LINK] if not provided.'
 result=await call_ai(system,prompt)
 return create_proposal(ProposalIn(lead_id=lead_id,subject=result.get('subject',''),body=result.get('body','')))

@app.get('/api/proposals')
def get_proposals(): return rows('SELECT proposals.*,leads.name AS lead_name,leads.email AS lead_email FROM proposals JOIN leads ON leads.id=proposals.lead_id ORDER BY proposals.created_at DESC')

@app.put('/api/proposals/{proposal_id}')
def update_proposal(proposal_id:int,data:ProposalIn):
 p=row('SELECT * FROM proposals WHERE id=?',(proposal_id,))
 if not p: raise HTTPException(404,'Proposal not found')
 if p['lead_id'] != data.lead_id: raise HTTPException(400,'Proposal lead cannot be changed')
 if p['status']=='Sent': raise HTTPException(400,'A sent proposal cannot be edited. Create a new draft instead.')
 with conn() as c: c.execute('UPDATE proposals SET subject=?,body=? WHERE id=?',(data.subject,data.body,proposal_id))
 log('proposal',f'Updated proposal draft #{proposal_id}')
 return row('SELECT * FROM proposals WHERE id=?',(proposal_id,))

@app.post('/api/proposals/send')
def send_proposal(data:SendIn):
 p=row('SELECT proposals.*,leads.name AS lead_name,leads.email AS lead_email FROM proposals JOIN leads ON leads.id=proposals.lead_id WHERE proposals.id=?',(data.proposal_id,))
 if not p: raise HTTPException(404,'Proposal not found')
 if not p['lead_email']: raise HTTPException(400,'No public business email is saved for this lead.')
 if row('SELECT email FROM suppression WHERE lower(email)=lower(?)',(p['lead_email'],)): raise HTTPException(400,'This email is on the opt-out/suppression list.')
 host=os.getenv('SMTP_HOST'); user=os.getenv('SMTP_USER'); password=os.getenv('SMTP_PASSWORD')
 if not all([host,user,password]): raise HTTPException(503,'SMTP is not configured. Add SMTP settings to .env.')
 msg=EmailMessage(); msg['Subject']=p['subject']; msg['From']=os.getenv('SMTP_FROM',user); msg['To']=p['lead_email']; msg.set_content(p['body'])
 try:
  with smtplib.SMTP(host,int(os.getenv('SMTP_PORT','587')),timeout=20) as s:
   s.starttls(context=ssl.create_default_context()); s.login(user,password); s.send_message(msg)
 except Exception as e: raise HTTPException(502,f'Email send failed: {type(e).__name__}')
 stamp=now()
 with conn() as c:
  c.execute("UPDATE proposals SET status='Sent',sent_at=? WHERE id=?",(stamp,data.proposal_id))
  c.execute("UPDATE leads SET status='Proposal Sent',updated_at=? WHERE id=?",(stamp,p['lead_id']))
 log('sent',f'Proposal emailed to {p["lead_email"]}')
 return {'ok':True,'sent_to':p['lead_email'],'sent_at':stamp}

@app.post('/api/meetings')
def add_meeting(data:MeetingIn):
 if not row('SELECT id FROM leads WHERE id=?',(data.lead_id,)): raise HTTPException(404,'Lead not found')
 try: datetime.fromisoformat(data.meeting_at)
 except ValueError: raise HTTPException(400,'Meeting date must be ISO format')
 with conn() as c: cur=c.execute('INSERT INTO meetings(lead_id,title,meeting_at,notes,created_at) VALUES(?,?,?,?,?)',(data.lead_id,data.title,data.meeting_at,data.notes,now())); mid=cur.lastrowid
 with conn() as c: c.execute("UPDATE leads SET status='Meeting Booked',updated_at=? WHERE id=?",(now(),data.lead_id))
 log('meeting',f'Meeting scheduled for lead #{data.lead_id} at {data.meeting_at}')
 return row('SELECT meetings.*,leads.name AS lead_name FROM meetings JOIN leads ON leads.id=meetings.lead_id WHERE meetings.id=?',(mid,))

@app.get('/api/meetings')
def get_meetings(): return rows('SELECT meetings.*,leads.name AS lead_name FROM meetings JOIN leads ON leads.id=meetings.lead_id ORDER BY meeting_at ASC')

@app.get('/api/analytics')
def analytics(month:str=''):
 month=month or date.today().strftime('%Y-%m')
 counts=row('''SELECT COUNT(*) total_leads,
 SUM(CASE WHEN status IN ('Qualified','Proposal Drafted','Proposal Sent','Meeting Booked','Won') THEN 1 ELSE 0 END) qualified,
 SUM(CASE WHEN status IN ('Proposal Drafted','Proposal Sent') THEN 1 ELSE 0 END) proposals,
 SUM(CASE WHEN status='Meeting Booked' THEN 1 ELSE 0 END) meetings,
 SUM(CASE WHEN status='Won' THEN 1 ELSE 0 END) won,
 SUM(CASE WHEN status='Lost' THEN 1 ELSE 0 END) lost FROM leads WHERE substr(created_at,1,7)=?''',(month,)) or {}
 audit_count=row("SELECT COUNT(*) n FROM audits WHERE substr(created_at,1,7)=?",(month,))['n']
 return {'month':month,'total_leads':counts.get('total_leads') or 0,'qualified':counts.get('qualified') or 0,'proposals':counts.get('proposals') or 0,'meetings':counts.get('meetings') or 0,'won':counts.get('won') or 0,'lost':counts.get('lost') or 0,'audits':audit_count,'conversion_rate':round((counts.get('won') or 0)/(counts.get('total_leads') or 1)*100,1)}

@app.post('/api/import/leads')
async def import_leads(file: UploadFile = File(...)):
    if not file.filename.lower().endswith('.csv'): raise HTTPException(400,'Upload a CSV file.')
    raw=await file.read()
    if len(raw)>5*1024*1024: raise HTTPException(413,'CSV must be under 5 MB.')
    try:
        reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
        if not reader.fieldnames or 'name' not in [x.strip().lower() for x in reader.fieldnames]: raise ValueError('CSV must include a name column.')
        count=0
        for item in reader:
            data={str(k).strip().lower(): (v or '').strip() for k,v in item.items() if k}
            name=data.get('name','')
            if not name: continue
            stamp=now()
            with conn() as c:
                cur=c.execute('INSERT INTO leads(name,industry,country,website,instagram,email,source_query,source_url,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(name,data.get('industry',''),data.get('country',''),data.get('website',''),data.get('instagram',''),data.get('email',''),data.get('source_query',''),data.get('source_url',''),data.get('notes',''),stamp,stamp))
                lid=cur.lastrowid
            refresh_score(lid); count+=1
        log('import',f'Imported {count} leads from CSV')
        return {'ok':True,'imported':count}
    except UnicodeDecodeError: raise HTTPException(400,'CSV must be UTF-8 encoded.')
    except (csv.Error,ValueError) as e: raise HTTPException(400,str(e))

@app.get('/api/optout')
def get_optouts(): return rows('SELECT * FROM suppression ORDER BY created_at DESC')

@app.post('/api/optout')
def add_optout(payload: dict):
    email=str(payload.get('email','')).strip().lower()
    if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$',email): raise HTTPException(400,'Enter a valid email address.')
    with conn() as c: c.execute('INSERT OR REPLACE INTO suppression(email,reason,created_at) VALUES(?,?,?)',(email,str(payload.get('reason','Opt-out'))[:200],now()))
    log('optout',f'Added {email} to suppression list')
    return {'ok':True,'email':email}

@app.delete('/api/optout/{email}')
def remove_optout(email: str):
    with conn() as c: cur=c.execute('DELETE FROM suppression WHERE lower(email)=lower(?)',(email,))
    if not cur.rowcount: raise HTTPException(404,'Suppression entry not found')
    log('optout',f'Removed {email} from suppression list')
    return {'ok':True}

@app.get('/api/activity')
def get_activity(): return rows('SELECT * FROM activity ORDER BY id DESC LIMIT 40')

@app.get('/api/export/leads.csv')
def export_csv():
 import csv, io
 data=rows('SELECT * FROM leads ORDER BY created_at DESC'); out=io.StringIO(); w=csv.DictWriter(out,fieldnames=list(data[0].keys()) if data else ['id','name']); w.writeheader(); w.writerows(data)
 path=DATA/'leads_export.csv'; path.write_text(out.getvalue(),encoding='utf-8-sig'); return FileResponse(path,filename='client-leads.csv',media_type='text/csv')

@app.get('/api/audits/{audit_id}/pdf')
def audit_pdf(audit_id:int):
 audit=row('SELECT audits.*,leads.name AS lead_name FROM audits JOIN leads ON leads.id=audits.lead_id WHERE audits.id=?',(audit_id,))
 if not audit: raise HTTPException(404,'Audit not found')
 try:
  from reportlab.lib.pagesizes import A4
  from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle
  from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
  from reportlab.lib import colors
  from reportlab.lib.units import mm
 except ImportError: raise HTTPException(503,'Install reportlab to export PDF.')
 path=DATA/f'audit-{audit_id}.pdf'; doc=SimpleDocTemplate(str(path),pagesize=A4,rightMargin=18*mm,leftMargin=18*mm,topMargin=18*mm,bottomMargin=18*mm)
 styles=getSampleStyleSheet(); story=[Paragraph('CLIENT ACQUISITION AI',styles['Title']),Paragraph(f'{audit["audit_type"]} Audit: {audit["lead_name"]}',styles['Heading1']),Paragraph(f'Generated: {audit["created_at"]} | Score: {audit["score"]}/10',styles['Normal']),Spacer(1,10)]
 obj=json.loads(audit['result_json'])
 def add_value(label,value,level=2):
  story.append(Paragraph(str(label).replace('&','&amp;'),styles['Heading2' if level==2 else 'Heading3']))
  if isinstance(value,list):
   for item in value:
    if isinstance(item,dict): item=' | '.join(f'{k}: {v}' for k,v in item.items())
    story.append(Paragraph('• '+str(item).replace('&','&amp;'),styles['BodyText']))
  elif isinstance(value,dict):
   for k,v in value.items(): story.append(Paragraph(f'<b>{k}</b>: {str(v)}'.replace('&','&amp;'),styles['BodyText']))
  else: story.append(Paragraph(str(value).replace('&','&amp;'),styles['BodyText']))
  story.append(Spacer(1,5))
 for k,v in obj.items(): add_value(k.replace('_',' ').title(),v)
 doc.build(story); return FileResponse(path,filename=f'{audit["lead_name"].replace(" ","-")}-{audit["audit_type"].lower()}-audit.pdf',media_type='application/pdf')


# --- Automated prospecting workflow -------------------------------------------------
def _tavily_search(q, limit=10, country="India"):
    key = os.getenv("TAVILY_API_KEY", "").strip()
    if not key:
        raise HTTPException(503, "Automatic lead discovery requires TAVILY_API_KEY in .env")

    r = requests.post(
        "https://api.tavily.com/search",
        json={
            "api_key": key,
            "query": f"{q} {country}",
            "max_results": min(max(limit, 1), 20),
            "search_depth": "basic"
        },
        timeout=30
    )
    r.raise_for_status()
    items = r.json().get("results", [])

    return [
        {
            "link": item.get("url", ""),
            "title": item.get("title", ""),
            "snippet": item.get("content", "")
        }
        for item in items
    ]

def _find_public_business_email(url):
    try:
        validate_public_url(url)
        r=requests.get(url,headers={'User-Agent':'Mozilla/5.0 ClientAcquisitionAI/2.0'},timeout=15,allow_redirects=False)
        r.raise_for_status()
        soup=BeautifulSoup(r.text[:1000000],'html.parser')
        candidates=[a.get('href','')[7:] for a in soup.select('a[href^="mailto:"]')]
        candidates += re.findall(r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}',soup.get_text(' ',strip=True),re.I)
        for addr in candidates:
            addr=addr.split('?')[0].strip(' .,:;<>')
            if re.match(r'^[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}$',addr,re.I) and not any(x in addr.lower() for x in ['example.com','wixpress.com','sentry.io']):
                return addr
    except Exception: pass
    return ''

def _capture_public_instagram(url, out_path):
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        raise RuntimeError('Playwright is not installed. Install requirements and run: playwright install chromium')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':1280,'height':1600}, device_scale_factor=1)
        page.goto(url, wait_until='domcontentloaded', timeout=30000)
        page.wait_for_timeout(3500)
        # Login walls / challenge pages are not treated as usable profile evidence.
        title=(page.title() or '').lower(); body=(page.locator('body').inner_text(timeout=5000) or '').lower()
        if 'login' in title or 'log in' in body[:1200] or 'challenge' in body[:1200]:
            browser.close(); raise RuntimeError('Instagram requires login or presents a challenge; profile was not captured.')
        page.screenshot(path=str(out_path), full_page=False)
        browser.close()
    return True

@app.post('/api/automation/run')
async def run_automation(data: AutoRunIn):
    # Run one user-authorized discovery-to-outreach pass; auto-send is separately gated by .env.
    keyword=data.niche.strip(); country=data.country.strip() or 'India'
    if not os.getenv("TAVILY_API_KEY", "").strip():
        raise HTTPException(503, "Automatic discovery needs TAVILY_API_KEY in the local .env file.")
    queries=[f'{keyword} businesses {country} official website',f'{keyword} brands {country} contact']
    found=[]
    for q in queries:
        try: found.extend(_tavily_search(q, max(5, data.limit), country))
        except Exception as e: log('automation',f'Search query failed: {type(e).__name__}')
    unique={}
    for x in found:
        url=x.get('link',''); host=urlparse(url).netloc.lower()
        if not _is_business_website_result(url, x.get('title', ''), x.get('snippet', '')):
            continue
        unique[url]=x
    added=[]
    for url,x in list(unique.items())[:data.limit]:
        host=urlparse(url).netloc.lower().removeprefix('www.')
        if row('SELECT id FROM leads WHERE website=? OR website=? LIMIT 1',(url,'https://'+host)): continue
        title=re.sub(r'\s*[|–-].*$','',x.get('title','')).strip() or host
        try:
            with conn() as c:
                cur=c.execute('''INSERT INTO leads(name,industry,country,website,source_query,source_url,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)''',(title,keyword,country,url,keyword,url,'Automatically discovered. Verify business identity and fit before outreach.',now(),now()))
                lid=cur.lastrowid
            refresh_score(lid); added.append(lid)
        except sqlite3.Error: continue
    processed=[]
    for lid in added:
        lead=row('SELECT * FROM leads WHERE id=?',(lid,))
        try:
            public_email=_find_public_business_email(lead['website'])
            if public_email:
                with conn() as c: c.execute('UPDATE leads SET email=?,updated_at=? WHERE id=?',(public_email,now(),lid))
                lead=row('SELECT * FROM leads WHERE id=?',(lid,))
            # Discover a matching public Instagram profile through the configured search provider.
            ig_items=_tavily_search(f'site:instagram.com "{lead["name"]}" {country}',3,country)
            ig_url=''
            for item in ig_items:
                candidate=item.get('link','').split('?')[0].rstrip('/')
                if 'instagram.com/' in candidate and re.match(r'https?://(www\.)?instagram\.com/[A-Za-z0-9_.]+/?$',candidate):
                    ig_url=candidate; break
            if not ig_url:
                processed.append({'lead_id':lid,'stage':'instagram_not_found'}); continue
            with conn() as c: c.execute('UPDATE leads SET instagram=?,updated_at=? WHERE id=?',(ig_url,now(),lid))
            shot=DATA/f'instagram_{lid}.png'
            _capture_public_instagram(ig_url,shot)
            raw=shot.read_bytes(); img='data:image/png;base64,'+base64.b64encode(raw).decode()
            system='You are an expert Instagram business profile auditor. Use only visible evidence. Do not infer account authenticity as fact. Return JSON only.'
            prompt=f'Audit the public Instagram screenshot for {lead["name"]} ({keyword}, {country}). Return JSON keys: profile_score (0-10), authenticity_indicators (array), risk_flags (array), top_3_fixes (array), evidence_notes (array), unverified (array), action_plan (array). Explicitly say authenticity cannot be guaranteed from a screenshot.'
            audit=await call_ai(system,prompt,img)
            with conn() as c: cur=c.execute('INSERT INTO audits(lead_id,audit_type,score,result_json,created_at) VALUES(?,?,?,?,?)',(lid,'Instagram',int(audit.get('profile_score',0)),json.dumps(audit),now())); aid=cur.lastrowid
            refresh_score(lid)
            # Create a grounded, personalized first-touch email from audit findings.
            issues=audit.get('top_3_fixes',[]) or audit.get('risk_flags',[])
            body=(f"Hi {lead['name']} team,\n\nI came across your Instagram profile while researching {keyword} brands. I noticed a few areas that may be worth reviewing:\n\n"+'\n'.join(f'• {str(v)}' for v in issues[:3])+f"\n\nI put together these observations based only on what is publicly visible. If useful, I can share a concise improvement plan.\n\nRegards")
            subject=f'3 Instagram improvements for {lead["name"]}'
            with conn() as c: cur=c.execute('INSERT INTO proposals(lead_id,subject,body,status,created_at) VALUES(?,?,?,?,?)',(lid,subject,body,'Draft',now())); pid=cur.lastrowid
            sent=False
            if os.getenv('AUTO_SEND_EMAIL','false').lower()=='true' and lead.get('email'):
                suppressed=row('SELECT email FROM suppression WHERE email=?',(lead['email'],))
                if not suppressed:
                    _send_email_message(lead['email'],subject,body)
                    with conn() as c: c.execute("UPDATE proposals SET status='Sent',sent_at=? WHERE id=?",(now(),pid)); c.execute("UPDATE leads SET status='Proposal Sent',updated_at=? WHERE id=?",(now(),lid))
                    sent=True
            processed.append({'lead_id':lid,'stage':'audited','audit_id':aid,'proposal_id':pid,'email_sent':sent})
        except Exception as e:
            log('automation',f'Lead #{lid} stopped at an integration error: {type(e).__name__}')
            processed.append({'lead_id':lid,'stage':'needs_setup_or_retry','reason':str(e)[:240]})
    details={'keyword':keyword,'country':country,'discovered':len(added),'processed':processed,'auto_send_enabled':os.getenv('AUTO_SEND_EMAIL','false').lower()=='true'}
    with conn() as c: c.execute('INSERT INTO automation_runs(keyword,status,details,created_at) VALUES(?,?,?,?)',(keyword,'Completed',json.dumps(details),now()))
    log('automation',f'Automation pass for {keyword}: {len(added)} new leads')
    return details

def _send_email_message(to_addr, subject, body):
    host=os.getenv('SMTP_HOST'); port=int(os.getenv('SMTP_PORT','587')); user=os.getenv('SMTP_USER'); password=os.getenv('SMTP_PASSWORD'); sender=os.getenv('SMTP_FROM') or user
    if not all([host,user,password,sender]): raise RuntimeError('SMTP is not fully configured')
    msg=EmailMessage(); msg['From']=sender; msg['To']=to_addr; msg['Subject']=subject; msg.set_content(body)
    with smtplib.SMTP(host,port,timeout=25) as server:
        server.starttls(context=ssl.create_default_context()); server.login(user,password); server.send_message(msg)

@app.post('/api/inbox/check')
def check_inbox():
    host=os.getenv('IMAP_HOST'); user=os.getenv('IMAP_USER'); password=os.getenv('IMAP_PASSWORD'); mailbox=os.getenv('IMAP_FOLDER','INBOX')
    if not all([host,user,password]): raise HTTPException(503,'Configure IMAP_HOST, IMAP_USER and IMAP_PASSWORD in .env first')
    try:
        box=imaplib.IMAP4_SSL(host,int(os.getenv('IMAP_PORT','993'))); box.login(user,password); box.select(mailbox)
        status,data=box.search(None,'UNSEEN'); ids=data[0].split() if status=='OK' else []; saved=[]
        for mid in ids[-100:]:
            status,msgdata=box.fetch(mid,'(RFC822)')
            if status!='OK' or not msgdata or not msgdata[0]: continue
            msg=email.message_from_bytes(msgdata[0][1]); sender=email.utils.parseaddr(msg.get('From',''))[1]
            subject=email.header.decode_header(msg.get('Subject',''))[0][0]; subject=subject.decode(errors='replace') if isinstance(subject,bytes) else subject
            body=''
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type()=='text/plain' and not part.get_filename():
                        try: body+=part.get_payload(decode=True).decode(part.get_content_charset() or 'utf-8',errors='replace')
                        except Exception: pass
            else:
                try: body=msg.get_payload(decode=True).decode(msg.get_content_charset() or 'utf-8',errors='replace')
                except Exception: body=''
            lead=row('SELECT id,name FROM leads WHERE email=? COLLATE NOCASE',(sender,))
            low=(subject+' '+body).lower(); typ='meeting_request' if any(w in low for w in ['meeting','book a call','schedule a call','available on','calendar invite']) else ('positive_reply' if any(w in low for w in ['interested','sounds good','yes','more details','let us talk','let’s talk']) else 'reply')
            with conn() as c: cur=c.execute('INSERT INTO inbox_events(sender,subject,body,lead_id,event_type,created_at) VALUES(?,?,?,?,?,?)',(sender,subject,body[:6000],lead['id'] if lead else None,typ,now())); saved.append(cur.lastrowid)
            log('inbox',f'New {typ.replace("_"," ")} from {sender or "unknown sender"}')
        box.logout(); return {'checked':len(ids),'new_events':len(saved)}
    except Exception as e: raise HTTPException(502,f'Inbox check failed: {type(e).__name__}: {e}')

@app.get('/api/inbox/events')
def inbox_events():
    return rows('SELECT inbox_events.*,leads.name AS lead_name FROM inbox_events LEFT JOIN leads ON leads.id=inbox_events.lead_id ORDER BY inbox_events.id DESC LIMIT 100')


_auto_worker_started=False
@app.on_event("startup")
def start_optional_automation_worker():
    global _auto_worker_started
    if _auto_worker_started or os.getenv('AUTO_PIPELINE_ENABLED','false').lower()!='true': return
    _auto_worker_started=True
    def worker():
        interval=max(1,int(os.getenv('AUTO_INTERVAL_HOURS','24')))*3600
        while True:
            try:
                keyword=os.getenv('AUTO_KEYWORD','').strip()
                if keyword: asyncio.run(run_automation(AutoRunIn(niche=keyword,country=os.getenv('AUTO_COUNTRY','India'),limit=int(os.getenv('AUTO_LEAD_LIMIT','10')))))
                if os.getenv('IMAP_HOST') and os.getenv('IMAP_USER') and os.getenv('IMAP_PASSWORD'): check_inbox()
            except Exception as exc: log('automation',f'Background run failed: {type(exc).__name__}')
            time.sleep(interval)
    threading.Thread(target=worker,daemon=True,name='client-acquisition-worker').start()

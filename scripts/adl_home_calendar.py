"""ADL and FAFL 2026 homepage calendar editor. Never edit MFL transaction settings."""
import hashlib
import http.cookiejar
from pathlib import Path
import os
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, Request

from bs4 import BeautifulSoup
from fafl_inactivity import MFL
from mfl_budget import guarded_open

# Pin each league's host, ID and last reviewed live Message 7 independently.
LEAGUE = os.environ.get('CALENDAR_LEAGUE', 'ADL')
BASE, LEAGUE_ID, REVIEWED = {
    'ADL': ('https://www46.myfantasyleague.com/2026/', '60206',
            '1c9d031e13834056e8cee1e95a1af72fee7e63e4b0e609cb5234b7edcfa805c6'),
    'FAFL': ('https://www43.myfantasyleague.com/2026/', '22686',
             '9fba2afc4e9884c3d2a52abd3b83295893b7480b0a78407b56c2abe5132a8177'),
}[LEAGUE]
HOME = BASE+'home/'+LEAGUE_ID


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def check(valid, reason):
    if not valid:
        raise RuntimeError(reason)


def label(element):
    return ' '.join(element.get_text(' ', strip=True).split())


def links(page, pattern):
    return {urljoin(BASE, a['href']) for a in page.select('a[href]')
            if re.fullmatch(pattern, label(a), re.I)}


def message_form(page):
    forms = [f for f in page.select('form') if f.select_one('textarea[name="MSG"]')]
    check(len(forms)==1,'No unique home page message editor')
    form, = forms
    return form


def select_calendar(client):
    page = client.editor()
    form = message_form(page)
    parts = urlsplit(client.page_url)
    query = parse_qs(parts.query)
    check(parts.path == '/2026/csetup' and query.get('L') == [LEAGUE_ID], 'Review setup link')
    current = form.select_one('input[name=NAME]')['value']
    check(re.fullmatch(r'[a-zA-Z_0-9]{1,30}', current), 'Unexpected module name')
    if 'data-league-countdown' in form.text:
        return client.page_url, form
    options = set()
    for a in page.select('a[href],option[value]'):
        href = a.get('href') or a.get('value','')
        dest = urlsplit(urljoin(client.page_url,href))
        params = parse_qs(dest.query)
        seven = re.search(r'(?<!\d)0?7(?!\d)',label(a))
        if dest.path == parts.path and params.get('L') == [LEAGUE_ID]:
            extra = {k:v[0] for k,v in params.items() if k not in ('L','C')}
            is_seven = any(re.fullmatch(r'[a-z_]*0?7',v,re.I) for v in extra.values())
            if (seven or is_seven) and (params.get('C')==query.get('C') or 'message' in label(a).lower()):
                options.add(dest.geturl())
    check(len(options)==1,'Cannot uniquely identify the calendar link')
    url, = options
    return url, message_form(client.load(url))


def normalized(text):
    return re.sub(r'\n+', '\n', text.strip().replace('\r','').replace('&amp;','&'))


def payload(form, html):
    check(form.get('method','').lower()=='post' and urljoin(BASE,form['action'])==BASE+'message',
          'Unexpected MFL editor action')
    data = {}
    for node in form.select('input[name],textarea[name],select[name]'):
        name = node['name']
        check(name in ('LEAGUE_ID','NAME','MSG','LABEL','IN_HEADER','IN_FOOTER') and name not in data,
              'Unexpected editor fields')
        if node.get('type') == 'checkbox' and not node.has_attr('checked'):
            continue
        data[name] = node.get('value','on' if node.get('type')=='checkbox' else '')
    check(data.get('LEAGUE_ID')==LEAGUE_ID and 'LABEL' in data and 'MSG' in data, 'Wrong MFL message form')
    print('Calendar field:',data['NAME'])
    check(re.fullmatch(r'[A-Za-z_]*0?7',data['NAME']),'Expected Home Page Message 7')
    text = normalized(form.select_one('textarea[name=MSG]').get_text())
    if text == normalized(html):
        return None
    check('data-league-countdown' in text and hashlib.sha256(text.encode()).hexdigest() == REVIEWED,
          'Current countdown differs from reviewed source')
    data['MSG'] = html.replace('\n','\r\n')
    return data


class Editor:
    def __init__(self):
        client = MFL(2026)
        client.login()
        self.cookie = client.cookie
        self.jar = http.cookiejar.CookieJar()
        self.opener = build_opener(NoRedirect(), HTTPCookieProcessor(self.jar))

    def load(self, url, data=None, role=False, redirects=2):
        check(url.startswith(BASE), 'Wrong league host or season')
        query = parse_qs(urlsplit(url).query)
        check(query.get('L',[LEAGUE_ID]) == [LEAGUE_ID], 'Wrong MFL league')
        req = Request(url, data=urlencode(data).encode() if data else None,
                      headers={'User-Agent':'ADL-Homepage-Calendar/1.0','Referer':HOME})
        self.jar.add_cookie_header(req)
        if 'MFL_USER_ID=' not in req.get_header('Cookie',''):
            req.add_unredirected_header('Cookie',(req.get_header('Cookie','')+'; MFL_USER_ID='+self.cookie).lstrip('; '))
        try:
            with guarded_open(self.opener.open, req, timeout=25) as response:
                raw = response.read().decode('utf-8')
        except HTTPError as exc:
            print('MFL HTTP status:',exc.code,'stage:',urlsplit(url).path.split('/')[2])
            if (role or data) and exc.code in (302,303):
                return None
            if not role and data is None and exc.code in (301,302,303,307,308):
                dest = urljoin(url, exc.headers.get('Location',''))
                target = urlsplit(dest)
                stage = target.path.split('/')[-1]
                print('MFL redirected read:',stage if stage in ('login','csetup','commissioner_setup','error','logout','options','rate_limit',LEAGUE_ID) else 'other')
                if redirects and dest.startswith(BASE):
                    if target.path == urlsplit(url).path and parse_qs(target.query) == query:
                        return self.load(dest, redirects=redirects-1)
                raise RuntimeError('MFL redirected the editor read')
            raise
        return BeautifulSoup(raw,'html.parser')

    def editor(self):
        page = self.load(HOME)
        role = links(page, 'Become Commissioner')
        print('Commissioner switch:',bool(role))
        if role:
            url, = role
            check(url.startswith(BASE+'logout?') and 'BECOME' in parse_qs(urlsplit(url).query),
                  'Unexpected commissioner link')
            self.load(url, role=True)
            page = self.load(HOME)
        check(not links(page, 'Become Commissioner'), 'Commissioner session unavailable')
        # MFL Help Center > Home Page Message Setup. FAFL's Setup menu
        # lists module placement, while the help link goes to the text editor.
        check(links(page,r'(?:League )?Setup'), 'No commissioner setup access')
        self.page_url = BASE+'csetup?L='+LEAGUE_ID+'&C=HMPGMSG'
        page = self.load(self.page_url)
        if not page.select_one('textarea[name=MSG]'):
            for phrase in ('access denied','not authorized','not allowed','not have permission',
                           'primary commissioner','only the commissioner','must be logged',
                           'commissioner lockout','restricted','not available','not permitted',
                           'commissioner privileges','permission denied','not enabled','not the commissioner',
                           'security','two-factor','email verification'):
                if phrase in label(page).lower():
                    print('MFL editor notice:',phrase)
            raise RuntimeError('MFL did not provide the Home Page Message form')
        return page


def main():
    html = Path(f'config/{LEAGUE.lower()}_home_calendar_2026.html').read_text()
    check(f'"leagueId":"{LEAGUE_ID}"' in html and f'"mflBase":"{BASE.rstrip("/")}"' in html
          and 'Past League Events' in html, 'Wrong league calendar export')
    # A redirected read can reflect an expired MFL session. Recheck the
    # entire navigation after a pause. Never retry a submitted edit.
    for attempt in range(3):
        try:
            client = Editor()
            url, form = select_calendar(client)
            break
        except RuntimeError as exc:
            if str(exc) != 'MFL redirected the editor read' or attempt == 2:
                raise
            time.sleep(45 * (attempt+1))
    data = payload(form, html)
    if data is None:
        print('Calendar already current')
        return
    if os.environ.get('PUBLISH') != 'true':
        print(f'Verified the reviewed {LEAGUE} calendar. Read only.')
        return
    client.load(BASE+'message', data=data)
    check(payload(message_form(client.load(url)), html) is None, 'Unverified MFL write')
    print(f'{LEAGUE} Home Page Message 7 saved and verified')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('Calendar check stopped:', type(exc).__name__,
              str(exc) if type(exc) is RuntimeError else '', 'line', __import__('traceback').extract_tb(exc.__traceback__)[-1].lineno)
        sys.exit(1)

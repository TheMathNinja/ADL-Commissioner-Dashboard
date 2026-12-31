"""ADL 2026 homepage calendar editor. Never edit MFL transaction settings."""
import hashlib
import http.cookiejar
from pathlib import Path
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, Request

from bs4 import BeautifulSoup
from fafl_inactivity import MFL
from mfl_budget import guarded_open

BASE = 'https://www46.myfantasyleague.com/2026/'
HOME = BASE+'home/60206'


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
    form, = [f for f in page.select('form') if f.select_one('textarea[name="MSG"]')]
    return form


def select_calendar(client):
    page = client.editor()
    form = message_form(page)
    parts = urlsplit(client.page_url)
    query = parse_qs(parts.query)
    check(parts.path == '/2026/csetup' and query.get('L') == ['60206'], 'Review setup link')
    current = form.select_one('input[name=NAME]')['value']
    check(re.fullmatch(r'[a-zA-Z_0-9]{1,30}', current), 'Unexpected module name')
    print('Selected message field:',current)
    if 'data-league-countdown' in form.text:
        return client.page_url, form
    options = set()
    for a in page.select('a[href],option[value]'):
        href = a.get('href') or a.get('value','')
        dest = urlsplit(urljoin(client.page_url,href))
        params = parse_qs(dest.query)
        seven = re.search(r'(?<!\d)0?7(?!\d)',label(a))
        if dest.path == parts.path and params.get('L') == ['60206']:
            extra = {k:v[0] for k,v in params.items() if k not in ('L','C')}
            is_seven = any(re.fullmatch(r'[a-z_]*0?7',v,re.I) for v in extra.values())
            if (seven or is_seven) and (params.get('C')==query.get('C') or 'message' in label(a).lower()):
                print('Message link:',list(extra), 'seventh:', is_seven)
                options.add(dest.geturl())
    if not options:
        print('Selectors:', [(x.name,x.get('name'),len(x.select('option'))) for x in page.select('select')])
        for a in page.select('a[href], option[value]'):
            if re.search(r'(?<!\d)0?7(?!\d)',label(a)):
                print('Seventh link:',a.name,urlsplit(a.get('href','')).path[:28], list(parse_qs(urlsplit(a.get('href','')).query)))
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
    check(data.get('LEAGUE_ID')=='60206' and 'LABEL' in data and 'MSG' in data, 'Wrong ADL message form')
    print('Calendar field:',data['NAME'])
    check(re.fullmatch(r'[A-Za-z_]*0?7',data['NAME']),'Expected Home Page Message 7')
    text = normalized(form.select_one('textarea[name=MSG]').get_text())
    if text == normalized(html):
        return None
    check('data-league-countdown' in text and hashlib.sha256(text.encode()).hexdigest()==
          '789a6e0c04ad540b0d7bbcb9deb5e3030bb95740fa926908b9eaff056f7d8a86',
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

    def load(self, url, data=None, role=False):
        check(url.startswith(BASE), 'Wrong league host or season')
        query = parse_qs(urlsplit(url).query)
        check(query.get('L',['60206']) == ['60206'], 'Wrong MFL league')
        req = Request(url, data=urlencode(data).encode() if data else None,
                      headers={'User-Agent':'ADL-Homepage-Calendar/1.0','Referer':HOME})
        self.jar.add_cookie_header(req)
        if 'MFL_USER_ID=' not in req.get_header('Cookie',''):
            req.add_unredirected_header('Cookie',(req.get_header('Cookie','')+'; MFL_USER_ID='+self.cookie).lstrip('; '))
        try:
            with guarded_open(self.opener.open, req, timeout=25) as response:
                raw = response.read().decode('utf-8')
        except HTTPError as exc:
            if (role or data) and exc.code in (302,303):
                return None
            raise
        return BeautifulSoup(raw,'html.parser')

    def editor(self):
        page = self.load(HOME)
        role = links(page, 'Become Commissioner')
        if role:
            url, = role
            check(url.startswith(BASE+'logout?') and 'BECOME' in parse_qs(urlsplit(url).query),
                  'Unexpected commissioner link')
            self.load(url, role=True)
            page = self.load(HOME)
        check(not links(page, 'Become Commissioner'), 'Commissioner session unavailable')
        for step in (r'(?:League )?Setup', r'(?:Edit )?(?:League )?Home ?Page Messages?',r'(?:Home ?Page )?Message #?7'):
            if any('data-league-countdown' in x.text for x in page.select('textarea')):
                break
            options = links(page, step)
            if not options:
                continue
            url, = options
            check(urlsplit(url).path.split('/')[-1] in ('setup','options','csetup','commissioner_setup','league_setup'), 'Review setup page')
            self.page_url = url
            page = self.load(url)
        return page


def main():
    html = Path('config/adl_home_calendar_2026.html').read_text()
    client = Editor()
    url, form = select_calendar(client)
    data = payload(form, html)
    if data is None:
        print('Calendar already current')
        return
    if os.environ.get('PUBLISH') != 'true':
        print('Verified the reviewed ADL calendar. Read only.')
        return
    client.load(BASE+'message', data=data)
    check(payload(message_form(client.load(url)), html) is None, 'Unverified MFL write')
    print('ADL Home Page Message 7 saved and verified')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('Calendar check stopped:', type(exc).__name__,
              str(exc) if type(exc) is RuntimeError else '', 'line', __import__('traceback').extract_tb(exc.__traceback__)[-1].lineno)
        sys.exit(1)

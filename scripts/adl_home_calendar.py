"""ADL 2026 homepage calendar editor. Never edit MFL transaction settings."""
import http.cookiejar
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
    selector = form.select_one('select[name="NAME"]')
    print('MFL editor:', urlsplit(client.page_url).path, list(parse_qs(urlsplit(client.page_url).query)))
    if selector:
        print('Selector:', selector.get('onchange','')[:160] if not re.search(r'cookie|token|login',selector.get('onchange',''),re.I) else 'dynamic')
        options = selector.select('option')
        for n,option in enumerate(options[:9]):
            value = option.get('value','')
            print('Option',n, value if re.fullmatch('[a-zA-Z0-9_]{1,25}',value) else 'other',
                  re.match(r'^(?:(?:Home Page )?Message )?#?\d+', label(option), re.I)[0] if re.match(r'^(?:(?:Home Page )?Message )?#?\d+', label(option), re.I) else 'custom label')
        candidates = [opt for opt in options if re.fullmatch(r'(?:[a-z_]+)?0?7', opt.get('value',''),re.I)]
        if len(candidates)==1:
            parts = urlsplit(client.page_url)
            params = parse_qs(parts.query)
            params['NAME'] = [candidates[0]['value']]
            url = parts._replace(query=urlencode(params, doseq=True)).geturl()
            form = message_form(client.load(url))
    for e in form.select('input,select,textarea'):
        print(e.name, e.get('name'), e.get('type'), 'checked' in e.attrs)
    text = form.select_one('textarea[name="MSG"]').get_text()
    print('Calendar editor:',len(text), 'data-league-countdown' in text)
    if 'data-league-countdown' in text:
        import hashlib
        print('Calendar digest:',hashlib.sha256(text.replace('\\r','').strip().encode()).hexdigest())
    return form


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
    check(os.environ.get('PUBLISH') != 'true', 'Read-only inspection')
    select_calendar(Editor())


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('Calendar check stopped:', type(exc).__name__,
              str(exc) if type(exc) is RuntimeError else '', 'line', __import__('traceback').extract_tb(exc.__traceback__)[-1].lineno)
        sys.exit(1)

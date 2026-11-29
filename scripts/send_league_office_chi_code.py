"""Deliver only the pinned Chicago League Office code recipient."""
import json
import os
import re
import urllib.request

from send_plain_email import send_payload

ENDPOINT = 'https://adl-league-office-review.fili-mikey.chatgpt.site/api/internal/chi-code-delivery'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    mail_key = os.environ['ADL_OFFICE_CHI_MAIL_KEY']
    site_token = os.environ['ADL_OFFICE_CHI_SITE_TOKEN']
    mike = os.environ['ADL_OFFICE_CHI_RECIPIENT'].strip().lower()
    if not re.fullmatch(r'[0-9a-f]{64}', mail_key) or not site_token or not re.fullmatch(r'[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}', mike):
        raise RuntimeError('Chicago delivery configuration is incomplete')
    opener = urllib.request.build_opener(NoRedirect())

    def office(payload):
        request = urllib.request.Request(ENDPOINT,
            data=json.dumps(payload).encode(),
            headers={'Authorization': 'Bearer ' + mail_key,
                     'OAI-Sites-Authorization': 'Bearer ' + site_token,
                     'Content-Type': 'application/json'},
            method='POST')
        with opener.open(request, timeout=12) as response:
            return json.load(response)

    for _ in range(4):
        item = office({'action': 'claim'})
        if item == {}:
            return
        if not re.fullmatch(r'[0-9a-f]{64}', item.get('id', '')) or not re.fullmatch(r'[0-9]{8}', item.get('code', '')):
            raise RuntimeError('Chicago code delivery returned an invalid item')
        send_payload({'to': [mike], 'subject': 'Your ADL League Office sign-in code',
                      'body': 'Your League Office sign-in code is ' + item['code'] +
                      '. It expires in 10 minutes. If you did not request it, discard this message.'})
        if office({'action': 'sent', 'id': item['id']}).get('ok') is not True:
            raise RuntimeError('League Office did not confirm delivery')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Chicago code delivery could not be verified (' + type(error).__name__ + ').')
        raise SystemExit(1)

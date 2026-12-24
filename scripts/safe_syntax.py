"""Narrow repair class. Only restore a reviewed, byte-identical shared helper."""
from hashlib import sha256
import re

REPOS = ['TheMathNinja/'+s for s in ('ADL-GM-Dashboard','FAFL-GM-Dashboard',
                                    'ADL-Commissioner-Dashboard','Chicago-Bears-Lineup-Guardian')]
DIRS = ['adl','fafl','commissioner','guardian']
FILES = {'scripts/live_unit_status.py':'742d0bbf113aa407b21a9d5c675ae51d2bf8b942ba7bc9515743c4d9b58ceffa',
         'scripts/nfl_live_calendar.py':'42c0f2cd613bcf8d3eee000a328002e7c2adcccd427cfd4a31b7bda7c3c2e8e2'}


def correction(path, broken, sibling):
    if sha256(sibling).hexdigest()!=FILES[path]:
        return None
    try:
        compile(broken,path,'exec')
    except SyntaxError as error:
        n=error.lineno
    else:
        return None
    lines=broken.splitlines(keepends=True)
    if not n or n>len(lines) or not re.fullmatch(rb' *def [a-zA-Z_]\w*\([^\n]*\)\r?\n',lines[n-1]):
        return None
    lines[n-1]=lines[n-1].replace(b')\r\n',b'):\r\n').replace(b')\n',b'):\n')
    if b''.join(lines)!=sibling:
        return None
    compile(sibling,path,'exec')
    return n,lines[n-1].decode().rstrip()


def ticket(target, refs):
    if not re.fullmatch(r'fix-[01]-[01]-[1-9]\d{0,17}-[1-9]\d{0,5}',target):
        raise ValueError('Invalid target')
    if len(refs)!=4 or not all(re.fullmatch('[a-f0-9]{40}',ref) for ref in refs):
        raise ValueError('Invalid revision')
    return 'fix-'+sha256(('|'.join([target,*refs])).encode()).hexdigest()


def fields(target):
    _,league,index,_,_=target.split('-')
    return int(league),list(FILES)[int(index)]

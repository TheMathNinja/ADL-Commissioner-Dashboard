"""Run the existing email producer and drain only its confirmed notices in parallel."""
import os
from pathlib import Path
import subprocess
import sys
import time

from inactivity_slack import main as drain


def run(league, command):
    token = os.environ.pop('BYLAWS_BOT_TOKEN', '')
    directory = os.environ.get('INACTIVITY_OUTBOX')
    if not token or not directory:
        return subprocess.call(command)
    folder = Path(directory)
    # Keep the bot token out of the mail process and MFL/SMTP credentials
    # out of Slack delivery. The final workflow step checks any failures.
    child = subprocess.Popen(command)
    for key in list(os.environ):
        if key not in {'INACTIVITY_OUTBOX','GH_TOKEN','GITHUB_TOKEN','GITHUB_REPOSITORY',
                       'PATH','LANG','HOME','SSL_CERT_FILE','SSL_CERT_DIR'}:
            del os.environ[key]
    os.environ['BYLAWS_BOT_TOKEN'] = token
    failed = False
    while True:
        finished = child.poll() is not None
        try:
            if folder.is_dir() and any(folder.glob('*.json')):
                drain(league)
        except (Exception, SystemExit):
            failed = True
        if finished:
            break
        time.sleep(.25)
    if failed:
        (folder/'.failed').touch()
    return child.returncode


if __name__ == '__main__':
    sys.exit(run(sys.argv[1],sys.argv[2:]))

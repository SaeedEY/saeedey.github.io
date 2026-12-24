from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from tempfile import TemporaryDirectory
from pathlib import Path
from functools import partial
import argparse
import json
import shutil

parser = argparse.ArgumentParser()
parser.add_argument('--host', default='127.0.0.1', help='Listen address inside the preview server')
parser.add_argument('--online-page', help='Trusted deployed HTTPS CV page for printable private QR codes')
args = parser.parse_args()
if args.online_page is not None and not args.online_page.startswith('https://'):
    parser.error('--online-page requires an HTTPS URL')

root=Path(__file__).resolve().parent
with TemporaryDirectory() as folder:
    for name in ('assets','posts','data'):
        shutil.copytree(root/name,Path(folder)/name)
    if args.online_page:
        app = Path(folder) / 'assets' / 'app.js'
        app.write_text(app.read_text().replace("const ONLINE_PAGE = '';",
                                               f'const ONLINE_PAGE = {json.dumps(args.online_page)};', 1))
    shutil.copy(root/'index.html',folder)
    with ThreadingHTTPServer((args.host,8000),partial(SimpleHTTPRequestHandler,directory=folder)) as server:
        print('http://127.0.0.1:8000/#/cv')
        server.serve_forever()

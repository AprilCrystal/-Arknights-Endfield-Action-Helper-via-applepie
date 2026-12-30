"""Small stdio MCP client for this checkout. No installation or background service."""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
here=Path(__file__).resolve().parent
parser=argparse.ArgumentParser()
parser.add_argument('action',choices=('list','screenshot','press'))
parser.add_argument('key',nargs='?')
parser.add_argument('--pid',type=int)
parser.add_argument('--ms',type=int,default=100)
parser.add_argument('--cursor',nargs=2,type=int)
parser.add_argument('--format',choices=['scan','vk'],default='scan')
opt=parser.parse_args()
if opt.action=='press' and (not opt.key or opt.pid is None): parser.error('press KEY --pid PID [--ms MS]')

with subprocess.Popen([sys.executable,'-P',str(here/'server.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                      creationflags=subprocess.CREATE_NO_WINDOW) as server:
    def call(id,method,params=None):
        req={'jsonrpc':'2.0','method':method,'params':params or {}}
        if id is not None: req['id']=id
        server.stdin.write((json.dumps(req)+'\n').encode())
        server.stdin.flush()
        if id is None: return
        line=server.stdout.readline()
        if not line: raise RuntimeError('MCP server stopped')
        reply=json.loads(line)
        if reply.get('id')!=id or 'error' in reply: raise RuntimeError(reply)
        return reply['result']
    info=call(1,'initialize',{'protocolVersion':'2025-11-25','capabilities':{},
               'clientInfo':{'name':'actionmod-local-check','version':'1.0'}})
    call(None,'notifications/initialized')
    if opt.action=='list':
        print(info['serverInfo'],[tool['name'] for tool in call(2,'tools/list')['tools']])
    else:
        args={} if opt.action=='screenshot' else {'key':opt.key,'pid':opt.pid,'ms':opt.ms}
        if opt.action=='press': args['format']=opt.format
        if opt.cursor: args['cursor']=opt.cursor
        result=call(2,'tools/call',{'name':opt.action,'arguments':args})
        for block in result['content']:
            if block['type']=='text': print(block['text'])
            if block['type']=='image' and block['mimeType']=='image/png':
                out=here.parent/'bin'/'foreground.png'
                out.parent.mkdir(exist_ok=True)
                out.write_bytes(base64.b64decode(block['data'],validate=True))
                print(out)
        if result.get('isError'): sys.exit(2)


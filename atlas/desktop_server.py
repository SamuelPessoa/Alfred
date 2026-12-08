"""Desktop backend on a reserved ephemeral loopback socket."""
import argparse
import json
import os
import signal
import socket
from pathlib import Path
import uvicorn


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--ready-file',required=True)
    args=parser.parse_args()
    sock=socket.socket()
    sock.bind(('127.0.0.1',0))
    ready=Path(args.ready_file)
    temporary=ready.with_suffix('.tmp')
    temporary.write_text(json.dumps({'pid':os.getpid(),'port':sock.getsockname()[1]}))
    temporary.replace(ready)
    try:
        server=uvicorn.Server(uvicorn.Config('atlas.web.app:app',host='127.0.0.1',access_log=False,timeout_graceful_shutdown=3))
        server.run(sockets=[sock])
    finally:
        ready.unlink(missing_ok=True)
        sock.close()

if __name__=='__main__': main()

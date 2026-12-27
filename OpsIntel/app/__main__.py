"""Only supported launcher: fixed local listener, single process, no proxies."""
import sys
import uvicorn
from app.main import create_app

def main():
    if len(sys.argv)!=1:
        raise SystemExit("OpsIntel accepts no listener overrides. Use python -m app.")
    uvicorn.run(create_app(),host="127.0.0.1",port=8000,workers=1,reload=False,
                proxy_headers=False,forwarded_allow_ips="",access_log=False,server_header=False)

if __name__=="__main__": main()

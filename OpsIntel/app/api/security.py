"""ASGI perimeter: exact loopback host, CSRF, bounded bytes and safe headers."""
import re
import secrets
import logging
import time
from app.domain.ingestion import validation as v
from .contracts import error_response,strict_options

HOST=b"127.0.0.1:8000"
ORIGIN=b"http://"+HOST
HEADERS=((b"content-security-policy",b"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
         (b"x-content-type-options",b"nosniff"),(b"x-frame-options",b"DENY"),(b"referrer-policy",b"no-referrer"),(b"cache-control",b"no-store"))

class Perimeter:
    def __init__(self,app,*,token):
        self.app,self.token=app,token
    async def __call__(self,scope,receive,send):
        if scope["type"]!="http":
            if scope["type"]=="websocket":
                await send({"type":"websocket.close","code":1008}); return
            return await self.app(scope,receive,send)
        started=time.monotonic()
        rid=secrets.token_hex(16)
        state=scope.setdefault("state",{}); state["request_id"]=rid
        sent=False
        async def wrapped(message):
            nonlocal sent
            if message["type"]=="http.response.start":
                sent=True
                existing=[(k,val) for k,val in message.get("headers",[]) if k.lower() not in {a for a,_ in HEADERS} and k.lower()!=b"x-request-id"]
                message={**message,"headers":existing+list(HEADERS)+[(b"x-request-id",rid.encode())]}
                method=scope.get("method")
                route=getattr(scope.get("route"),"path","unmatched")
                code=next((val.decode("ascii") for k,val in existing if k==b"x-opsintel-error-code"),"-")
                logging.getLogger("uvicorn.error").info("request_id=%s method=%s route=%s status=%d error=%s elapsed_ms=%d",
                    rid,method if method in ("GET","POST","PATCH") else "OTHER",route,message["status"],code,int((time.monotonic()-started)*1000))
            await send(message)
        async def reject(code,message,field="request"):
            await error_response(rid,code,message,field=field)(scope,receive,wrapped)
        def vals(k): return [val for name,val in scope["headers"] if name.lower()==k]
        try:
            if vals(b"host")!=[HOST]: return await reject("host_not_allowed","Use the canonical local origin.","host")
            client=scope.get("client")
            # Real ASGI connections must come from the loopback listener. Test
            # harnesses use an explicit loopback client too.
            if client is not None and client[0]!="127.0.0.1": return await reject("forbidden_operation","Only local loopback requests are accepted.")
            raw_path=scope.get("raw_path",b"").lower(); path=scope.get("path","")
            if len(raw_path)>2048 or len(scope.get("query_string",b""))>8192 or b"%" in raw_path or re.search(rb"%(?![0-9a-fA-F]{2})",scope.get("query_string",b"")) or "\\" in path or any(x in (".","..") for x in path.split("/")):
                return await reject("malformed_request","Invalid route path or excessive query.")
            method=scope["method"]
            if method not in ("GET","POST","PATCH"):
                return await reject("forbidden_operation","Unsupported request method.")
            # Exact origin/token; no proxy headers consulted.
            origins=vals(b"origin"); sites=vals(b"sec-fetch-site")
            if (origins and origins!=[ORIGIN]) or (sites and sites not in ([b"same-origin"],[b"none"])):
                return await reject("origin_not_allowed","Cross-origin requests are not allowed.","origin")
            if method!="GET":
                if origins!=[ORIGIN]: return await reject("origin_not_allowed","Canonical Origin is required.","origin")
                supplied=vals(b"x-opsintel-csrf")
                if len(supplied)!=1 or not secrets.compare_digest(supplied[0],self.token.encode()):
                    return await reject("csrf_invalid","Refresh the local session and retry.","csrf")
            encoding=vals(b"content-encoding")
            if encoding and encoding!=[b"identity"]: return await reject("unsupported_content_encoding","Encoded bodies are not supported.")
            length=vals(b"content-length")
            if length and (len(length)!=1 or not re.fullmatch(rb"0|[1-9][0-9]{0,19}",length[0])):
                return await reject("malformed_request","Invalid Content-Length.")
            transfer=vals(b"transfer-encoding")
            if transfer and (transfer!=[b"chunked"] or length):
                return await reject("malformed_request","Ambiguous transfer framing.")
            declared=int(length[0]) if length else None
            if declared is not None and declared>v.MAX_BODY_BYTES: return await reject("body_too_large","Request exceeds 2 MiB.")
            media=b""; params={}
            if method!="GET":
                types=vals(b"content-type")
                if len(types)!=1 or len(types[0])>512: return await reject("unsupported_media_type","Supply one supported Content-Type.")
                media,params=strict_options(types[0])
                if media==b"application/json":
                    if params.keys()-{b"charset"} or params.get(b"charset",b"utf-8").lower()!=b"utf-8":
                        return await reject("invalid_encoding","UTF-8 JSON required.")
                elif media==b"multipart/form-data" and method=="POST" and re.fullmatch(r"/api/v1/datasets/[0-9]+/import-batches",path):
                    if params.keys()!={b"boundary"}: return await reject("malformed_multipart","Expected multipart boundary.")
                else: return await reject("unsupported_media_type","Unsupported request content type.")
            buffer=bytearray()
            while True:
                msg=await receive()
                if msg["type"]=="http.disconnect": return
                if msg["type"]!="http.request": return await reject("malformed_request","Unexpected body message.")
                chunk=msg.get("body",b"")
                if len(buffer)+len(chunk)>v.MAX_BODY_BYTES: return await reject("body_too_large","Request exceeds 2 MiB.")
                buffer.extend(chunk)
                if not msg.get("more_body",False): break
            if declared is not None and declared!=len(buffer):
                return await reject("malformed_request","Body length does not match Content-Length.")
            if method=="GET" and buffer: return await reject("malformed_request","GET body is not supported.")
            if media==b"application/json" and len(buffer)>v.MAX_PAYLOAD_BYTES:
                return await reject("upload_too_large","JSON exceeds 1 MiB.")
            state.update(raw_body=bytes(buffer),media=media,media_params=params)
            delivered=False
            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered=True
                    return {"type":"http.request","body":state["raw_body"],"more_body":False}
                return await receive()
            await self.app(scope,replay,wrapped)
        except v.ContractError as exc:
            if sent: raise
            await reject(exc.code,exc.message,exc.field)
        except Exception:
            if sent: raise
            await reject("internal_error","Unexpected local error; refer to request ID.")

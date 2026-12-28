from __future__ import annotations
import http.client
import json
import ssl
import time
from urllib.parse import urlsplit
from .config import read_secret
from .adaptive_limits import MetadataCache, advertised_context_from_models
from .recovery_classification import classify_recovery_reason

_MODEL_METADATA_CACHE = MetadataCache()

class ProviderError(Exception):
    def __init__(self,category):
        self.category=category
        # This is diagnostic metadata only. Retry authority stays with the
        # durable controller budget and recovery policy.
        self.failure_class=classify_recovery_reason(category)
        super().__init__(category)

ALLOWED_TOOL_TYPES={"function","custom","namespace"}  # local Codex tooling only

def error_category(status,raw=b""):
    if status in (401,403): return "auth"
    if status==402: return "quota"
    if status==413: return "payload"
    if status>=500: return "upstream"
    # Interpret structured error codes, never instructions or phrases in a message.
    try: data=json.loads(raw[:65536])
    except (ValueError,TypeError,RecursionError): data={}
    nodes=[data]; frontier=nodes
    for _ in range(3):
        children=[node.get(key) for node in frontier if isinstance(node,dict)
                  for key in ("error","response","incomplete_details")]
        frontier=[child for child in children if isinstance(child,dict)]
        nodes.extend(frontier)
    codes={node[key].lower() for node in nodes if isinstance(node,dict)
           for key in ("code","type","reason") if isinstance(node.get(key),str)}
    if codes & {"invalid_api_key","authentication_error","permission_denied"}: return "auth"
    if codes & {
        "insufficient_quota",
        "insufficient_balance",
        "billing_hard_limit_reached",
        "credits_exhausted",
        "payment_required",
    }: return "quota"
    if status==429: return "rate_limit"
    if codes & {"rate_limit_exceeded"}: return "rate_limit"
    if codes & {"context_length_exceeded","context_window_exceeded"}: return "provider_context"
    if codes & {"server_error","internal_server_error"}: return "upstream"
    return "provider_request"

class Orimise:
    def __init__(self,cfg,store):
        self.cfg=cfg; self.store=store
        self.key=read_secret(cfg.key_file)
        self.limits=cfg.adaptive_limits()

    def refresh_limits(self, force=False):
        """Fetch and validate /models metadata. Never logs response content."""
        now=time.time()
        policy=self.cfg.context_policy
        cached=_MODEL_METADATA_CACHE.get(self.cfg.mode,self.cfg.model,now,
                                         policy.refresh_interval_seconds)
        if cached is not None and not force:
            self.limits=self.cfg.adaptive_limits(cached)
            return self.limits
        endpoint=urlsplit(self.cfg.base_url)
        if endpoint.scheme!="https" or not endpoint.hostname:
            raise ProviderError("invalid_endpoint")
        connection=None
        try:
            connection=http.client.HTTPSConnection(endpoint.hostname,timeout=20,
                                                   context=ssl.create_default_context())
            path=endpoint.path.rstrip("/")+"/models"
            connection.request("GET",path,headers={"Authorization":"Bearer "+self.key,
                                                    "Accept":"application/json"})
            response=connection.getresponse()
            if response.status!=200:
                raise ProviderError("model_metadata_unavailable")
            raw=response.read(1024*1024+1)
            if len(raw)>1024*1024:
                raise ProviderError("model_metadata_invalid")
            payload=json.loads(raw)
            advertised=advertised_context_from_models(payload,self.cfg.model)
            self.limits=self.cfg.adaptive_limits(advertised)
            _MODEL_METADATA_CACHE.put(self.cfg.mode,self.cfg.model,advertised,now)
            return self.limits
        except ProviderError:
            raise
        except (OSError,http.client.HTTPException,ValueError,TypeError,RecursionError):
            raise ProviderError("model_metadata_invalid") from None
        finally:
            if connection is not None:
                connection.close()

    def _validate(self,body):
        if not isinstance(body,dict) or body.get("model")!=self.cfg.model:
            raise ProviderError("model_denied")
        for k in ("previous_response_id","conversation","background"):
            if body.get(k):
                raise ProviderError("remote_state_denied")
        tools=body.get("tools",[])
        if not isinstance(tools,list) or any(not isinstance(t,dict) or t.get("type") not in ALLOWED_TOOL_TYPES for t in tools):
            raise ProviderError("remote_tool_denied")
        def inspect(value,depth=0):
            if depth>64: raise ProviderError("request_nesting")
            if isinstance(value,dict):
                typ=value.get("type")
                if isinstance(typ,str) and any(x in typ.lower() for x in
                    ("image","audio","video","input_file","web_search","computer","code_interpreter","mcp","remote_shell")):
                    raise ProviderError("remote_content_denied")
                for item in value.values():inspect(item,depth+1)
            elif isinstance(value,list):
                for item in value:inspect(item,depth+1)
        inspect(body)
        for tool in tools:
            if tool.get("type")=="namespace":
                nested=tool.get("tools",[])
                if not isinstance(nested,list) or any(not isinstance(x,dict) or x.get("type") not in ("function","custom") for x in nested):
                    raise ProviderError("remote_tool_denied")
        limits=getattr(self,"limits",self.cfg.adaptive_limits())
        value=body.get("max_output_tokens",limits.max_output_tokens)
        if type(value) is not int or value<1:
            raise ProviderError("invalid_output")
        body["max_output_tokens"]=min(value,limits.max_output_tokens)
        body["store"]=False
        try: wire=json.dumps(body,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        except (ValueError,TypeError): raise ProviderError("invalid_json") from None
        # Explicit conservative byte envelope. No byte/token conversion or cache discount.
        if len(wire)>limits.max_payload_bytes:
            raise ProviderError("context_rotate")
        return wire

    def send(self,body,task=None,session=None,purpose="plan",on_chunk=None):
        wire=self._validate(body)
        try:
            current_key = read_secret(self.cfg.key_file)
        except (OSError, ValueError, RuntimeError):
            raise ProviderError("auth") from None

        if (
            not isinstance(current_key, str)
            or not current_key
            or len(current_key) > 8192
            or any(not 33 <= ord(ch) <= 126
                   for ch in current_key)
        ):
            raise ProviderError("auth")

        from .credential_guard import safe_credential_payload

        if not safe_credential_payload(
            wire,
            current_key,
            getattr(self, "key", None),
        ):
            raise ProviderError("secret_export_denied")

        try: request=self.store.reserve(self.cfg,task,session,purpose,len(wire))
        except ValueError as exc: raise ProviderError(str(exc)) from None
        connection=None
        status="ambiguous"; usage={}; accumulated=bytearray(); sse_pending=b""; completed=False
        try:
            endpoint=urlsplit(self.cfg.base_url)
            if endpoint.scheme != "https" or not endpoint.hostname:
                raise ProviderError("invalid_endpoint")
            path=endpoint.path.rstrip("/")+"/responses"
            connection=http.client.HTTPSConnection(endpoint.hostname,timeout=45,context=ssl.create_default_context())
            connection.request("POST",path,body=wire,headers={
                "Authorization":"Bearer "+current_key,"Content-Type":"application/json","Accept":"application/json, text/event-stream"})
            r=connection.getresponse()
            if r.status!=200:
                category=error_category(r.status,r.read(65536))
                status=category
                raise ProviderError(category)
            if on_chunk:
                on_chunk(None,r.getheader("Content-Type","application/json"),r.status)
            deadline=time.monotonic()+90
            while True:
                if time.monotonic()>deadline:
                    raise ProviderError("upstream_timeout")
                if task and not self.store.may_continue(task):
                    raise ProviderError("cancelled")
                chunk=r.read1(16384)
                if not chunk: break
                accumulated.extend(chunk)
                if len(accumulated)>8*1024*1024:
                    raise ProviderError("response_too_large")
                if on_chunk: on_chunk(chunk,None,None)
                if body.get("stream"):
                    sse_pending+=chunk
                    while b"\n" in sse_pending:
                        line,sse_pending=sse_pending.split(b"\n",1)
                        if not line.startswith(b"data:"): continue
                        try: data=json.loads(line[5:].strip())
                        except (ValueError,UnicodeError): continue
                        if not isinstance(data,dict):continue
                        if data.get("type") in ("error","response.failed","response.incomplete"):
                            msg=json.dumps(data).encode()
                            status=error_category(400,msg)
                            raise ProviderError(status)
                        if data.get("type")=="response.completed":
                            response=data.get("response")
                            if not isinstance(response,dict):
                                raise ProviderError("invalid_response")
                            completed=True
                            usage=response.get("usage") or {}
            if body.get("stream"):
                if not completed:
                    raise ProviderError("network_or_response")
                if not usage:
                    status="usage_unknown"
                else: status="ok"
                return None
            result=json.loads(accumulated)
            if not isinstance(result,dict):
                raise ProviderError("invalid_response")
            if result.get("status") not in (None,"completed"):
                status=error_category(400,json.dumps(result.get("error") or result.get("incomplete_details") or {}).encode())
                raise ProviderError(status)
            usage=result.get("usage") or {}
            status="ok"
            return result
        except ProviderError as exc:
            if exc.category not in ("network_or_response","upstream_timeout"):
                status=exc.category
            raise
        except TimeoutError:
            raise ProviderError("upstream_timeout") from None
        except (OSError,http.client.HTTPException,ValueError,TypeError) as exc:
            raise ProviderError("network_or_response") from None
        finally:
            try:
                if connection is not None: connection.close()
            except (OSError,http.client.HTTPException):
                pass
            finally:
                self.store.complete_request(request,status,usage if isinstance(usage,dict) else {})

    def decide(self,prompt,*,task=None):
        body={"model":self.cfg.model,"input":prompt,"store":False}
        if self.cfg.mode == "xpiki": body["reasoning"]={"effort":"high"}
        if task is None:
            result=self.send(body,purpose="controller")
        else:
            result=self.send(
                body,task=task,purpose="controller"
            )
        if not isinstance(result,dict):
            raise ProviderError("invalid_plan")

        output=result.get("output",[])

        if not isinstance(output,list):
            raise ProviderError("invalid_plan")

        parts=[]

        for item in output:
            if not isinstance(item,dict):
                raise ProviderError("invalid_plan")

            if item.get("type")!="message":
                continue

            content=item.get("content",[])

            if not isinstance(content,list):
                raise ProviderError("invalid_plan")

            for block in content:
                if not isinstance(block,dict):
                    raise ProviderError("invalid_plan")

                if block.get("type")=="output_text":
                    value=block.get("text")

                    if not isinstance(value,str):
                        raise ProviderError("invalid_plan")

                    parts.append(value)

        try:
            plan=json.loads("".join(parts))
        except (ValueError,TypeError,RecursionError):
            raise ProviderError("invalid_plan") from None

        if not isinstance(plan,dict):
            raise ProviderError("invalid_plan")

        return plan

class MockAI:
    def decide(self,prompt):
        # deterministic backend for offline testing (no real research claimed).
        return {"action":"task","title":"Review next improvement",
                "objective":"Inspect the project, document one testable improvement and verify the existing tests."}

"""Typed choices from an already configured online provider, preserving only final replies."""
import json
import os
import threading
import time
import urllib.request
from pathlib import Path


class CloudMenu:
    def __init__(self,path,model):
        self.path=Path(path);self.model=model;self.lock=threading.Lock();self.count=0
        if model=="minimax":
            self.wire="MiniMax-M3.1-Flash";self.url="https://api.minimax.cn/v1/chat/completions";key="MINIMAX_CODING_API_KEY"
        elif model=="glm":
            self.wire="glm-5.3-flash";self.url="https://opencode.ai/inference/go/openai/v1/chat/completions";key="OPENCODE_GO_API_KEY"
        else:raise ValueError(model)
        self.key=os.environ[key]

    def choose(self,messages,options,context):
        with self.lock:
            self.count+=1;num=self.count
        msgs=[dict(m) for m in messages]
        msgs[-1]["content"]+="\nReturn only a JSON object with one key choice. Its string value must be exactly one of: "+", ".join(options)+"."
        payload=dict(model=self.wire,messages=msgs,temperature=1 if self.model=="minimax" else 0,
                     max_tokens=512,response_format={"type":"json_object"},reasoning_effort="low")
        record=dict(call=num,context=context,request=payload,started=time.monotonic())
        try:
            req=urllib.request.Request(self.url,data=json.dumps(payload).encode(),headers={
                "Authorization":"Bearer "+self.key,"Content-Type":"application/json","User-Agent":"SuperAgent-OpenRA/1.0"})
            with urllib.request.urlopen(req,timeout=50) as resp:reply=json.load(resp)
            if not reply.get("choices"):
                status=reply.get("base_resp") or {}
                record["provider_status_code"]=status.get("status_code")
                raise ValueError("provider returned no choices")
            choice=reply["choices"][0];content=choice["message"]["content"].strip()
            if "</think>" in content:content=content.rsplit("</think>",1)[1].strip()
            if content.startswith("```") and content.endswith("```"):content=content.split("\n",1)[-1][:-3].strip()
            record["reply"]={k:reply[k] for k in ("id","model","usage","system_fingerprint") if k in reply}
            record["reply"]["choices"]=[dict(finish_reason=choice["finish_reason"],message=dict(role="assistant",content=content))]
            label=json.loads(content)["choice"]
            if label not in options or choice["finish_reason"]!="stop":raise ValueError("invalid label or incomplete response")
            record["choice"]=label
            return num,label
        except Exception as e:
            record["error"]=type(e).__name__+((" "+str(e.code)) if hasattr(e,"code") else "")
            raise RuntimeError(record["error"]) from None
        finally:
            record["finished"]=time.monotonic()
            with self.lock,self.path.open("a",encoding="utf8") as f:f.write(json.dumps(record,ensure_ascii=False)+"\n")

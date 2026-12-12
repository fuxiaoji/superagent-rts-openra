"""Local llama.cpp inference. Every invocation sends a fresh HTTP completion request."""
import json
import threading
import time
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:33197/v1/chat/completions"
WEIGHT = "cf44e402252ca8679d76e19ea20c20a56c2967e9376e3dddb7f031559bce5dac"


class LiveQwen:
    def __init__(self, ledger, url=URL, cache_prompt=None, weight_sha256=WEIGHT):
        self.weight_sha256 = weight_sha256
        self.url = url
        self.cache_prompt = cache_prompt
        self.path = Path(ledger)
        self.lock = threading.Lock()
        self.count = 0

    def choose(self, messages, options, context):
        with self.lock:
            self.count += 1
            call = self.count
        schema = {"type":"object","properties":{"choice":{"type":"string","enum":list(options)}},
                  "required":["choice"],"additionalProperties":False}
        payload = dict(model="local-qwen",messages=messages,temperature=0,seed=407,max_tokens=28,
                       response_format={"type":"json_schema","json_schema":{"name":"decision","schema":schema}})
        if self.cache_prompt is not None:
            payload["cache_prompt"] = self.cache_prompt
        begin = time.monotonic()
        record = dict(call=call,context=context,request=payload,started=begin,weight_sha256=self.weight_sha256)
        try:
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(self.url,data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"})
            with op.open(req,timeout=40) as f:
                reply = json.load(f)
            record.update(reply=reply)
            choice = json.loads(reply["choices"][0]["message"]["content"])["choice"]
            if choice not in options or reply["choices"][0]["finish_reason"]!="stop":
                raise ValueError("invalid or incomplete choice")
            record["choice"] = choice
            return call,choice
        except Exception as err:
            record["error"] = repr(err)
            raise
        finally:
            record["finished"] = time.monotonic()
            with self.lock,self.path.open("a",encoding="utf8") as f:
                f.write(json.dumps(record,ensure_ascii=False)+"\n")

    def complete(self, system, prompt, context):
        task = json.loads(prompt)
        options = sorted(task["catalog"])
        messages = [{"role":"system","content":"Interpret a civilian courier request. Choose the catalog sign matching BOTH the color clue and the shape clue."},
                    {"role":"user","content":task["request"]+"\nAvailable signs: "+", ".join(options)}]
        try:
            call,choice=self.choose(messages,options,context)
            return dict(call=call,content=json.dumps({"checkpoint":choice}),finish_reason="stop")
        except Exception as err:
            return dict(error=repr(err))



"""Read public Reddit/X signals. Never run text from sources or call a model."""
import argparse
import fcntl
import html
import json
import logging
import math
import os
import random
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from urllib.parse import urlparse, urljoin, quote
from zoneinfo import ZoneInfo

try:
    from .validate import validate
except ImportError:
    from validate import validate

UTC = timezone.utc
HCM = ZoneInfo("Asia/Ho_Chi_Minh")


class RequestLimit(Exception): pass
class RunTimeLimit(Exception): pass
class ReadOnlyViolation(Exception): pass
class SourceFailure(Exception): pass


def iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, UTC)
    if not isinstance(value, str): return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try: dt = datetime.strptime(value, "%a %b %d %H:%M:%S %z %Y")
        except ValueError: return None
    return dt.astimezone(UTC) if dt.tzinfo else None


def integer(value):
    return value if type(value) is int else None


def count(value):
    return value if type(value) is int and value >= 0 else None


def text(value, limit):
    return html.unescape(value if isinstance(value, str) else "")[:limit]


def safe_error(exc, budget=None):
    if isinstance(exc, RunTimeLimit) or (budget and budget.clock() >= budget.deadline): return "Run time budget exhausted; collection may be incomplete"
    if isinstance(exc, RequestLimit) or (budget and budget.used >= budget.limit): return "Request budget exhausted; collection may be incomplete"
    if isinstance(exc, ReadOnlyViolation): return "Request blocked by read-only destination policy"
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None) or getattr(exc, "status_code", None)
    if type(code) is int and code > 0: return "HTTP " + str(code)
    if isinstance(exc, SourceFailure): return str(exc)  # Only our own fixed messages.
    return "Request or parsing failed (" + type(exc).__name__ + ")"


class Budget:
    """Gate every curl_cffi request, including upstream bootstrap and redirects."""
    def __init__(self, limit=400, sleeper=time.sleep, clock=time.monotonic):
        self.limit, self.used, self.sleeper, self.clock = limit, 0, sleeper, clock
        self.deadline = clock() + 45 * 60
        self.last = None
        self.cooldowns = {}
    def before(self):
        if self.clock() >= self.deadline: raise RunTimeLimit()
        if self.used >= self.limit: raise RequestLimit()
        if self.last is not None:
            delay = random.uniform(2, 5) - (self.clock() - self.last)
            if delay > 0: self.sleeper(delay)
        self.used += 1
    def wait_for_host(self, host):
        wait = self.cooldowns.get(host, 0) - self.clock()
        if wait > 0:
            if self.clock() + wait + 25 >= self.deadline:
                raise SourceFailure("Source rate limit extends past the run time budget")
            self.sleeper(wait)
    @staticmethod
    def check(method, url, headers, body=None):
        u = urlparse(url)
        if u.scheme != "https" or u.username or u.password or u.port not in (None, 443):
            raise ReadOnlyViolation()
        host = u.hostname
        reddit = host in ("www.reddit.com", "old.reddit.com") and bool(re.fullmatch(r"/r/[A-Za-z0-9_]+/(?:top\.json|comments/[a-z0-9]+\.json)", u.path))
        x = host == "x.com" and (u.path in ("/", "/home", "/i/jf/") or bool(re.fullmatch(r"/i/api/graphql/[A-Za-z0-9_-]+/(?:UserByScreenName|UserTweets|TweetDetail)", u.path)))
        asset = host == "abs.twimg.com" and u.path.endswith(".js")
        search = host == "x.com" and bool(re.fullmatch(r"/i/api/graphql/[A-Za-z0-9_-]+/SearchTimeline", u.path))
        if method.upper() == "POST" and search:
            variables = body.get("variables") if isinstance(body,dict) else None
            if not isinstance(variables,dict) or set(variables)-{"rawQuery","count","querySource","product","cursor"}: raise ReadOnlyViolation()
            if not re.fullmatch(r"from:[A-Za-z0-9_]+ since:\d{4}-\d{2}-\d{2} until:\d{4}-\d{2}-\d{2} -filter:retweets",str(variables.get("rawQuery",""))): raise ReadOnlyViolation()
            if variables.get("product")!="Latest" or variables.get("querySource")!="typed_query": raise ReadOnlyViolation()
            if type(variables.get("count")) is not int or not 1<=variables["count"]<=40: raise ReadOnlyViolation()
            if set(body)-{"variables","queryId","features"} or body.get("queryId")!=u.path.split("/")[-2]: raise ReadOnlyViolation()
        elif method.upper() != "GET" or not (reddit or x or asset): raise ReadOnlyViolation()
        lowered = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        if asset and any(k in lowered for k in ("cookie", "authorization", "x-csrf-token")): raise ReadOnlyViolation()
        cookie = lowered.get("cookie", "")
        if reddit and ("auth_token=" in cookie or "ct0=" in cookie): raise ReadOnlyViolation()
        if (x or search) and "reddit_session=" in cookie: raise ReadOnlyViolation()
    def __enter__(self):
        from curl_cffi.requests import Session
        self.session_class = Session
        self.original = Session.request
        owner = self
        def guarded(session, method, url, *args, **kwargs):
            if args: raise ReadOnlyViolation()
            kwargs["timeout"] = min(float(kwargs.get("timeout") or 20), 20)
            kwargs["allow_redirects"] = False
            # Redirects are handled here so each network request is counted.
            for redirect in range(4):
                owner.check(method, url, kwargs.get("headers", {}), kwargs.get("json"))
                for rate_attempt in range(2):
                    owner.wait_for_host(urlparse(url).hostname)
                    owner.before()
                    try: response = owner.original(session, method, url, **kwargs)
                    finally: owner.last = owner.clock()
                    if response.status_code != 429: break
                    delay = 60.0
                    retry = response.headers.get("retry-after", "")
                    try:
                        seconds = float(retry)
                        if math.isfinite(seconds): delay = max(60.0, seconds)
                    except (ValueError, TypeError):
                        try:
                            from email.utils import parsedate_to_datetime
                            delay = max(60.0, (parsedate_to_datetime(retry)-datetime.now(UTC)).total_seconds())
                        except (ValueError, TypeError, OverflowError): pass
                    owner.cooldowns[urlparse(url).hostname] = owner.clock() + delay
                    print(json.dumps({"rateLimitedHost":urlparse(url).hostname,"cooldownSeconds":min(int(delay),2700),"retry":rate_attempt==0}),flush=True)
                    if rate_attempt: break
                if response.status_code not in (301, 302, 303, 307, 308): return response
                location = response.headers.get("location")
                if not location: return response
                next_url = urljoin(str(response.url), location)
                if urlparse(next_url).hostname != urlparse(url).hostname:
                    kwargs["headers"] = {k:v for k,v in kwargs.get("headers",{}).items() if k.lower() not in ("cookie", "authorization", "x-csrf-token")}
                    session.cookies.clear()
                url = next_url
                # params have already been encoded into the first redirect URL.
                kwargs.pop("params", None)
            raise SourceFailure("Too many redirects")
        Session.request = guarded
        return self
    def __exit__(self, *args): self.session_class.request = self.original


def source_names(path):
    names=[]
    for line in path.read_text().splitlines():
        value=line.strip()
        if not value or value.startswith("#"): continue
        if not re.fullmatch(r"[A-Za-z0-9_]+", value): raise ValueError("Invalid source name")
        if value.lower() not in {n.lower() for n in names}: names.append(value)
    return names


def redact(value, secrets):
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[REDACTED]").replace(quote(secret, safe=""), "[REDACTED]")
        return value
    if isinstance(value, list): return [redact(v, secrets) for v in value]
    if isinstance(value, dict): return {k:redact(v,secrets) for k,v in value.items()}
    return value


def reddit_collect(names, cookie, anchor, error, smoke=False):
    from curl_cffi import requests
    rows=[]; cutoff=anchor-timedelta(hours=24)
    if not cookie:
        for name in names: error("reddit:"+name, "Missing REDDIT_SESSION")
        return rows
    with requests.Session(impersonate="chrome", trust_env=False) as session:
        headers={"Cookie":"reddit_session="+cookie, "Accept":"application/json"}
        for name in names:
            try:
                r=session.get("https://www.reddit.com/r/"+name+"/top.json",params={"t":"day","limit":15,"raw_json":1},headers=headers)
                r.raise_for_status(); data=r.json()
                if not isinstance(data,dict) or not isinstance(data.get("data",{}).get("children"),list): raise SourceFailure("Invalid Reddit listing response")
                posts=[c["data"] for c in data["data"]["children"] if c.get("kind")=="t3" and isinstance(c.get("data"),dict)]
                selected=[]
                for p in posts:
                    created=parse_time(p.get("created_utc"))
                    if created is None:
                        error("reddit:"+name,"Post missing valid timestamp"); continue
                    if not cutoff <= created <= anchor: continue
                    if not re.fullmatch(r"[a-z0-9]+",str(p.get("id",""))):
                        error("reddit:"+name,"Post missing valid ID"); continue
                    selected.append((p,created))
                for index,(p,created) in enumerate(selected[:15]):
                    row={"subreddit":name,"title":text(p.get("title"),10000),"url":"https://www.reddit.com/r/"+name+"/comments/"+p["id"]+"/","author":p.get("author") if isinstance(p.get("author"),str) else "[deleted]","score":integer(p.get("score")),"comments":count(p.get("num_comments")),"created":iso(created),"text":text(p.get("selftext"),1500),"topComments":[]}
                    if index < 5:
                        try:
                            r=session.get("https://www.reddit.com/r/"+name+"/comments/"+p["id"]+".json",params={"sort":"top","limit":5,"raw_json":1},headers=headers)
                            r.raise_for_status(); detail=r.json()
                            if not isinstance(detail,list) or len(detail)<2: raise SourceFailure("Invalid Reddit comments response")
                            for c in detail[1].get("data",{}).get("children",[]):
                                if c.get("kind")!="t1" or not isinstance(c.get("data"),dict): continue
                                d=c["data"]
                                row["topComments"].append({"author":d.get("author") if isinstance(d.get("author"),str) else "[deleted]","score":integer(d.get("score")),"text":text(d.get("body"),600)})
                                if len(row["topComments"])==5: break
                        except Exception as exc: error("reddit:"+name+":comments:"+p["id"],safe_error(exc))
                    rows.append(row)
            except Exception as exc: error("reddit:"+name,safe_error(exc))
            print(json.dumps({"source":"reddit:"+name,"posts":sum(r["subreddit"]==name for r in rows)}),flush=True)
    return rows


def walk(value):
    if isinstance(value,dict):
        yield value
        for item in value.values(): yield from walk(item)
    elif isinstance(value,list):
        for item in value: yield from walk(item)


def x_parse(data, handle):
    """Use raw upstream JSON so absent metrics stay null, never default to zero."""
    found={}
    for d in walk(data):
        legacy=d.get("legacy")
        if not isinstance(legacy,dict) or not isinstance(d.get("rest_id"),str): continue
        if not ("full_text" in legacy or "created_at" in legacy and "conversation_id_str" in legacy): continue
        user=d.get("core",{}).get("user_results",{}).get("result",{})
        author=(user.get("core",{}).get("screen_name") or user.get("legacy",{}).get("screen_name"))
        if not isinstance(author,str) or author.lower()!=handle.lower(): continue
        if legacy.get("retweeted_status_result") or legacy.get("retweeted_status_id_str"): continue
        if str(legacy.get("full_text","")).startswith("RT @"): continue
        created=parse_time(legacy.get("created_at"))
        if not created or not d["rest_id"].isdigit(): continue
        note=d.get("note_tweet",{}).get("note_tweet_results",{}).get("result",{})
        found[d["rest_id"]]={"id":d["rest_id"],"handle":author,"created":created,"text":text(note.get("text") or legacy.get("full_text"),20000),"parent":legacy.get("in_reply_to_status_id_str"),"replyTo":legacy.get("in_reply_to_screen_name"),"conversation":legacy.get("conversation_id_str"),"likes":count(legacy.get("favorite_count")),"reposts":count(legacy.get("retweet_count")),"replies":count(legacy.get("reply_count"))}
    return found


def bottom_cursor(data):
    cursors=[d.get("value") for d in walk(data) if d.get("cursorType")=="Bottom" and isinstance(d.get("value"),str)]
    return cursors[-1] if cursors else None


def x_group(tweets, handle, anchor):
    cutoff=anchor-timedelta(hours=24)
    recent={k:v for k,v in tweets.items() if cutoff <= v["created"] <= anchor}
    groups={}
    for key,t in recent.items():
        root=key;seen={key};parent=t.get("parent")
        # Join only parent links between this author's own posts, not unrelated replies.
        while parent in recent and parent not in seen:
            root=parent;seen.add(parent);parent=recent[parent].get("parent")
        groups.setdefault(root,[]).append(t)
    rows=[]
    for parts in groups.values():
        parts.sort(key=lambda p:(p["created"],int(p["id"])))
        p=parts[0]
        is_thread=len(parts)>1 or any(t.get("parent") and str(t.get("replyTo","")).lower()==handle.lower() for t in parts)
        rows.append({"handle":handle,"url":"https://x.com/"+handle+"/status/"+p["id"],"created":iso(p["created"]),"text":"\n\n".join(t["text"] for t in parts)[:3000],"isThread":is_thread,"likes":p["likes"],"reposts":p["reposts"],"replies":p["replies"]})
    return sorted(rows,key=lambda p:p["created"],reverse=True)


def x_collect(names, auth, ct0, anchor, error, budget, smoke=False):
    if not auth or not ct0:
        for name in names: error("x:"+name,"Missing TWITTER_AUTH_TOKEN or TWITTER_CT0")
        return []
    import twitter_cli.client as upstream
    from twitter_cli.client import TwitterClient
    class MemoryClient(TwitterClient):
        def _load_ct_cache(self): return False
        def _save_ct_cache(self,*args,**kwargs): pass
        def _graphql_post(self,operation_name,*args,**kwargs):
            if operation_name!="SearchTimeline": raise ReadOnlyViolation()
            return super()._graphql_post(operation_name,*args,**kwargs)
    try:
        client=MemoryClient(auth,ct0,rate_limit_config={"requestDelay":3,"maxRetries":0,"maxCount":200})
    except Exception as exc:
        for name in names: error("x:"+name,safe_error(exc,budget))
        return []
    rows=[]; cutoff=anchor-timedelta(hours=24)
    for name in names:
        tweets={}; cursor=None; reached=False
        try:
            query="from:"+name+" since:"+cutoff.date().isoformat()+" until:"+(anchor+timedelta(days=1)).date().isoformat()+" -filter:retweets"
            for page in range(1 if smoke else budget.limit):
                variables={"rawQuery":query,"count":40,"querySource":"typed_query","product":"Latest"}
                if cursor: variables["cursor"]=cursor
                raw=client._graphql_post("SearchTimeline",variables,upstream.FEATURES)
                if not isinstance(raw.get("data",{}).get("search_by_raw_query"),dict): raise SourceFailure("Invalid X search response")
                previous=set(tweets)
                batch=x_parse(raw,name);tweets.update(batch)
                nxt=bottom_cursor(raw)
                if not nxt or not batch or batch and max(p["created"] for p in batch.values()) < cutoff:
                    reached=True;break
                if nxt==cursor or not (set(tweets)-previous):
                    error("x:"+name,"Search pagination stopped advancing; coverage may be incomplete")
                    reached=True;break
                cursor=nxt
            if not reached and not smoke: error("x:"+name,"Search request limit reached; 24-hour coverage may be incomplete")
            recent=[t for t in tweets.values() if cutoff <= t["created"] <= anchor]
            # Date-bounded search already includes author replies. Expand only missing self-parent chains.
            roots=[];known=set()
            for t in sorted(recent,key=lambda p:p["created"],reverse=True):
                if not t.get("parent") or t["parent"] in tweets or str(t.get("replyTo","")).lower()!=name.lower(): continue
                conv=t.get("conversation") or t["id"]
                if conv not in known:known.add(conv);roots.append(t)
            limit=1 if smoke else len(roots)
            for t in roots[:limit]:
                try:
                    variables={"focalTweetId":t["id"],"referrer":"tweet","with_rux_injections":False,"includePromotedContent":False,"rankingMode":"Relevance","withCommunity":True,"withQuickPromoteEligibilityTweetFields":True,"withBirdwatchNotes":True,"withVoice":True}
                    raw=client._graphql_get("TweetDetail",variables,upstream.FEATURES,field_toggles={"withArticleRichContentState":True,"withArticlePlainText":False,"withGrokAnalyze":False,"withDisallowedReplyControls":False})
                    tweets.update(x_parse(raw,name))
                    if bottom_cursor(raw): error("x:"+name+":thread:"+t["id"],"Thread response has more pages; author continuation may be incomplete")
                except Exception as exc: error("x:"+name+":thread:"+t["id"],safe_error(exc,budget))
            result=x_group(tweets,name,anchor);rows.extend(result)
            print(json.dumps({"source":"x:"+name,"fetchedOwnRecords":len(tweets),"postsOrThreads":len(result)}),flush=True)
        except Exception as exc:
            rows.extend(x_group(tweets,name,anchor))
            error("x:"+name,safe_error(exc,budget))
    return rows


def retention(folder, today):
    removed=[]
    for p in folder.glob("????-??-??.json"):
        try: old=date.fromisoformat(p.stem)
        except ValueError: continue
        if old < today-timedelta(days=30) and p.is_file() and not p.is_symlink():
            p.unlink();removed.append(p.name)
    return removed


def publish(root, day):
    """Never stage changes outside signals, nor accidentally commit a pre-staged file."""
    def git(*args):
        return subprocess.run(["git","-C",str(root),*args],capture_output=True,text=True,timeout=60,check=True)
    staged=git("diff","--cached","--name-only","-z").stdout.split("\0")
    if any(p and not p.startswith("signals/") for p in staged): raise SourceFailure("Publish refused: unrelated files are staged")
    git("add","-A","--","signals/")
    if git("diff","--cached","--name-only","--","signals/").stdout.strip():
        git("commit","-m","signals: "+day,"--only","--","signals/")
    git("push","origin","HEAD:main")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument("--env-file",type=Path)
    parser.add_argument("--no-push",action="store_true")
    parser.add_argument("--smoke",action="store_true",help="One subreddit and one X account; not used by timer")
    args=parser.parse_args();root=args.root.resolve()
    lock=(root/".collector.lock").open("a")
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Another collection is already running",flush=True);return 1
    logging.disable(logging.CRITICAL)
    os.environ["PYTHONDONTWRITEBYTECODE"]="1"
    Path(os.environ.get("HOME", "/tmp/cto-neuro-signals")).mkdir(parents=True, exist_ok=True)
    for k in ("HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","http_proxy","https_proxy","all_proxy","TWITTER_PROXY"):
        os.environ.pop(k,None)
    envfile=args.env_file or root/".env"
    values={};env_error=None
    try:
        s=envfile.stat()
        if envfile.is_symlink() or s.st_mode & 0o777 != 0o600 or s.st_uid!=os.getuid(): raise SourceFailure("Credential file must be owned by collector UID with mode 600")
        from dotenv import dotenv_values
        values=dotenv_values(envfile,interpolate=False)
    except Exception as exc: env_error=safe_error(exc)
    anchor=datetime.now(UTC).replace(microsecond=0);today=anchor.astimezone(HCM).date()
    doc={"date":today.isoformat(),"generatedAt":iso(anchor),"windowHours":24,"reddit":[],"x":[],"errors":[]}
    seen_errors=set()
    def error(source,message):
        key=(source,message)
        if key not in seen_errors:
            doc["errors"].append({"source":source,"message":message});seen_errors.add(key)
            print(json.dumps(redact({"sourceError":source,"message":message},[v for v in values.values() if isinstance(v,str) and v])),flush=True)
    if env_error:error("credentials",env_error)
    names={}
    for kind,filename in (("reddit","subreddits.txt"),("x","x_accounts.txt")):
        try:names[kind]=source_names(root/"config"/filename)
        except Exception as exc:names[kind]=[];error(kind+":config",safe_error(exc))
        if not names[kind]:error(kind+":config","No configured sources")
        if args.smoke:names[kind]=names[kind][:1]
    budget=Budget()
    try:
        switch=(root/"config/x_enabled.txt").read_text().strip().lower()
        if switch not in ("true","false"): raise ValueError()
        x_enabled=switch=="true"
    except FileNotFoundError:x_enabled=True
    except Exception:
        x_enabled=False;error("x:config","Invalid X enable switch")
    try:
        with budget:
            doc["reddit"]=reddit_collect(names["reddit"],values.get("REDDIT_SESSION"),anchor,error,args.smoke)
            if x_enabled:
                doc["x"]=x_collect(names["x"],values.get("TWITTER_AUTH_TOKEN"),values.get("TWITTER_CT0"),anchor,error,budget,args.smoke)
            else:
                for name in names["x"]:error("x:"+name,"X disabled: platform denied account search access; owner review required")
    except Exception as exc:error("collector",safe_error(exc,budget))
    if not doc["reddit"] and not doc["x"] and not doc["errors"]:error("collector","No signals collected")
    secrets=[v for k,v in values.items() if isinstance(v,str) and v]
    doc=redact(doc,secrets)
    problems=validate(doc)
    if problems:
        # Preserve the required valid output even when an upstream response is malformed.
        doc["reddit"]=[];doc["x"]=[]
        doc["errors"].append({"source":"validation","message":"Collected records failed schema validation; discarded"})
        if validate(doc):print("FATAL: cannot produce valid document",flush=True);return 2
    folder=root/"signals";folder.mkdir(exist_ok=True)
    data=json.dumps(doc,ensure_ascii=False,indent=2)+"\n"
    for secret in secrets:
        if secret and secret in data:raise RuntimeError("Secret safety check failed")
    for name in (today.isoformat()+".json","latest.json"):
        p=folder/name;temp=folder/(name+".tmp")
        temp.write_text(data);temp.replace(p)
    removed=retention(folder,today)
    summary={"date":doc["date"],"generatedAt":doc["generatedAt"],"requests":budget.used,"reddit":{n:sum(p["subreddit"]==n for p in doc["reddit"]) for n in names["reddit"]},"x":{n:sum(p["handle"]==n for p in doc["x"]) for n in names["x"]},"errors":doc["errors"],"removedOldFiles":len(removed)}
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    if not args.no_push:
        try:publish(root,today.isoformat());print("PUSH_OK",flush=True)
        except Exception:print("PUSH_FAILED: output retained for retry",flush=True);return 1
    return 0


if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as exc:
        # Never print upstream exception bodies, headers, cookie values or tracebacks.
        print("FATAL: "+type(exc).__name__,flush=True)
        raise SystemExit(2)

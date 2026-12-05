import copy
import json
import subprocess
import tempfile
import unittest
import sys
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from unittest.mock import patch

from collector.collect import Budget, ReadOnlyViolation, RequestLimit, iso, integer, redact, retention, publish, SourceFailure, x_parse, x_group
from collector.validate import validate


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,5,0,30,tzinfo=timezone.utc)
        self.doc={"date":"2026-12-05","generatedAt":iso(self.now),"windowHours":24,"reddit":[],"x":[],"errors":[{"source":"test","message":"No data"}]}
    def tweet(self, ident="123", parent=None, replyto=None, metrics=True):
        d={"rest_id":ident,"core":{"user_results":{"result":{"legacy":{"screen_name":"simonw"}}}},"legacy":{"created_at":"Sat Dec 05 00:00:00 +0000 2026","full_text":"text "+ident,"conversation_id_str":"123"}}
        if parent:d["legacy"]["in_reply_to_status_id_str"]=parent
        if replyto:d["legacy"]["in_reply_to_screen_name"]=replyto
        if metrics:d["legacy"].update(favorite_count=0,retweet_count=2,reply_count=3)
        return d
    def test_empty_output_requires_error(self):
        self.assertEqual(validate(self.doc),[])
        self.doc["errors"]=[]
        self.assertTrue(validate(self.doc))
    def test_missing_metrics_stay_null(self):
        parsed=x_parse(self.tweet(metrics=False),"simonw")
        row=x_group(parsed,"simonw",self.now)[0]
        self.assertIsNone(row["likes"])
        self.assertIsNone(row["reposts"])
        self.assertIsNone(row["replies"])
    def test_real_zero_preserved(self):
        row=x_group(x_parse(self.tweet(),"simonw"),"simonw",self.now)[0]
        self.assertEqual(row["likes"],0)
        self.assertIsNone(integer(False))
    def test_foreign_authors_and_retweets_excluded(self):
        self.assertEqual(x_parse(self.tweet(),"karpathy"),{})
        d=self.tweet();d["legacy"]["retweeted_status_result"]={"result":{}}
        self.assertEqual(x_parse(d,"simonw"),{})
    def test_own_reply_chain_joined_and_capped(self):
        a=self.tweet();b=self.tweet("124","123","simonw")
        a["legacy"]["full_text"]="a"*2000;b["legacy"]["full_text"]="b"*2000
        rows=x_group(x_parse([a,b],"simonw"),"simonw",self.now)
        self.assertEqual(len(rows),1);self.assertTrue(rows[0]["isThread"])
        self.assertEqual(len(rows[0]["text"]),3000)
    def test_self_reply_is_thread_even_when_parent_is_outside_window(self):
        rows=x_group(x_parse(self.tweet('124','123','simonw'),'simonw'),'simonw',self.now)
        self.assertTrue(rows[0]['isThread'])
    def test_unrelated_replies_not_joined_by_conversation(self):
        a=self.tweet();b=self.tweet("124","999","someone_else")
        rows=x_group(x_parse([a,b],"simonw"),"simonw",self.now)
        self.assertEqual(len(rows),2)
        self.assertTrue(all(not r["isThread"] for r in rows))
    def test_old_and_future_posts_excluded(self):
        d=self.tweet();d["legacy"]["created_at"]="Wed Dec 02 00:00:00 +0000 2026"
        self.assertEqual(x_group(x_parse(d,"simonw"),"simonw",self.now),[])
        d["legacy"]["created_at"]="Sun Dec 06 00:00:00 +0000 2026"
        self.assertEqual(x_group(x_parse(d,"simonw"),"simonw",self.now),[])
    def test_validator_rejects_wrong_time_and_numeric_types(self):
        row=x_group(x_parse(self.tweet(),"simonw"),"simonw",self.now)[0]
        self.doc["x"]=[row]
        self.assertEqual(validate(self.doc),[])
        row["likes"]=True;self.assertTrue(validate(self.doc));row["likes"]=None
        row["created"]="2026-12-01T00:00:00Z";self.assertTrue(validate(self.doc))
    def test_budget_does_not_send_401st_request(self):
        budget=Budget(sleeper=lambda _:None,clock=lambda:0)
        for _ in range(400):budget.before()
        with self.assertRaises(RequestLimit):budget.before()
        self.assertEqual(budget.used,400)
    def test_pause_between_requests(self):
        clock=[0.0];delays=[]
        def sleep(n):delays.append(n);clock[0]+=n
        budget=Budget(sleeper=sleep,clock=lambda:clock[0]);budget.last=0
        with patch('collector.collect.random.uniform',return_value=3):budget.before()
        self.assertEqual(delays,[3])
    def test_rate_limit_wait_and_deadline_are_enforced(self):
        clock=[0.0]
        budget=Budget(sleeper=lambda n:clock.__setitem__(0,clock[0]+n),clock=lambda:clock[0])
        budget.cooldowns['www.reddit.com']=60
        budget.wait_for_host('www.reddit.com')
        self.assertEqual(clock[0],60)
        budget.cooldowns['www.reddit.com']=budget.deadline
        with self.assertRaises(SourceFailure):budget.wait_for_host('www.reddit.com')
    def test_request_policy_blocks_writes_localhost_and_cookie_leaks(self):
        for method,url,headers in [("POST","https://x.com/i/api/graphql/id/CreateTweet",{}),("GET","http://www.reddit.com/r/a/top.json",{}),("GET","https://127.0.0.1/",{}),("GET","https://x.com/logout",{}),("GET","https://abs.twimg.com/a.js",{"Cookie":"secret"}),("GET","https://www.reddit.com/r/a/top.json",{"Cookie":"auth_token=secret"})]:
            with self.subTest(url=url):
                with self.assertRaises(ReadOnlyViolation):Budget.check(method,url,headers)
        Budget.check("GET","https://www.reddit.com/r/LocalLLaMA/top.json",{"Cookie":"reddit_session=secret"})
    def test_redacts_nested_source_and_error_text(self):
        self.assertEqual(redact({"text":["a secret/value b secret%2Fvalue"]},["secret/value"]),{"text":["a [REDACTED] b [REDACTED]"]})
    def test_only_specific_read_search_post_is_allowed(self):
        body={'queryId':'id','variables':{'rawQuery':'from:simonw since:2026-12-04 until:2026-12-06 -filter:retweets','count':40,'querySource':'typed_query','product':'Latest'},'features':{}}
        Budget.check('POST','https://x.com/i/api/graphql/id/SearchTimeline',{},body)
        body['variables']['tweet_text']='unwanted write'
        with self.assertRaises(ReadOnlyViolation):Budget.check('POST','https://x.com/i/api/graphql/id/SearchTimeline',{},body)
    def test_retention_preserves_latest_and_unrelated_files(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            for n in ['2026-10-01.json','2026-11-05.json','2026-12-05.json','latest.json','2026-99-99.json','notes.txt']:(p/n).write_text('{}')
            removed=retention(p,date(2026,12,5))
            self.assertEqual(removed,['2026-10-01.json'])
            self.assertTrue((p/'latest.json').exists())
    def test_publish_refuses_unrelated_staged_change(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);subprocess.run(['git','init','-q',d],check=True)
            (p/'README.md').write_text('unrelated')
            subprocess.run(['git','-C',d,'add','README.md'],check=True)
            with self.assertRaises(SourceFailure):publish(p,'2026-12-05')
    def test_missing_credentials_still_creates_valid_both_files(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'config').mkdir()
            (p/'config/subreddits.txt').write_text('LocalLLaMA\n')
            (p/'config/x_accounts.txt').write_text('simonw\n')
            result=subprocess.run([sys.executable,str(Path(__file__).resolve().parents[1]/'collector/collect.py'),'--root',d,'--no-push'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stdout)
            doc=json.loads((p/'signals/latest.json').read_text())
            self.assertEqual(validate(doc),[])
            self.assertEqual(doc['reddit'],[]);self.assertEqual(doc['x'],[])
            self.assertTrue(doc['errors'])
            self.assertEqual((p/'signals/latest.json').read_bytes(),(p/'signals'/str(doc['date']+'.json')).read_bytes())


if __name__=='__main__':unittest.main()

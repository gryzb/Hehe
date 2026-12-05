"""Validate a signals document without network access or third-party packages."""
import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse


def utc(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", value):
        raise ValueError("expected UTC ISO 8601 timestamp ending in Z")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def validate(doc):
    errors = []
    def require(ok, message):
        if not ok:
            errors.append(message)
    if not isinstance(doc, dict):
        return ["document must be an object"]
    require(set(doc) == {"date", "generatedAt", "windowHours", "reddit", "x", "errors"}, "invalid document fields")
    try:
        date.fromisoformat(doc.get("date", ""))
        require(bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", doc["date"])), "invalid date")
    except (ValueError, TypeError, KeyError):
        errors.append("invalid date")
    try:
        anchor = utc(doc.get("generatedAt"))
    except (ValueError, TypeError):
        anchor = None
        errors.append("invalid generatedAt")
    require(type(doc.get("windowHours")) is int and doc["windowHours"] == 24, "windowHours must be 24")
    for key in ("reddit", "x", "errors"):
        require(isinstance(doc.get(key), list), key + " must be an array")
    if errors:
        return errors
    counts, commented, seen = Counter(), Counter(), set()
    def number(value):
        return value is None or (type(value) is int and value >= 0)
    def timestamp(value, label):
        try:
            dt = utc(value)
            require(anchor - timedelta(hours=24) <= dt <= anchor, label + " outside collection window")
        except (ValueError, TypeError):
            errors.append(label + " invalid timestamp")
    for p in doc["reddit"]:
        if not isinstance(p, dict):
            errors.append("Reddit post must be an object"); continue
        require(set(p) == {"subreddit", "title", "url", "author", "score", "comments", "created", "text", "topComments"}, "invalid Reddit fields")
        for k in ("subreddit", "title", "url", "author", "text"):
            require(isinstance(p.get(k), str), "Reddit " + k + " must be a string")
        if not all(isinstance(p.get(k), str) for k in ("subreddit", "url", "text")):
            continue
        counts[p["subreddit"]] += 1
        require(counts[p["subreddit"]] <= 15, "more than 15 posts per subreddit")
        require(len(p["text"]) <= 1500, "Reddit text too long")
        u = urlparse(p["url"])
        require(u.scheme == "https" and u.netloc == "www.reddit.com" and "/comments/" in u.path, "invalid Reddit URL")
        require(p["url"] not in seen, "duplicate URL"); seen.add(p["url"])
        # Reddit scores can be negative; comment counts cannot.
        require(p.get("score") is None or type(p.get("score")) is int, "invalid Reddit score")
        require(number(p.get("comments")), "invalid Reddit comment count")
        timestamp(p.get("created"), "Reddit created")
        comments = p.get("topComments")
        require(isinstance(comments, list), "topComments must be an array")
        if not isinstance(comments, list): continue
        require(len(comments) <= 5, "more than five top comments")
        if comments: commented[p["subreddit"]] += 1
        require(commented[p["subreddit"]] <= 5, "comments collected for more than five posts")
        for c in comments:
            if not isinstance(c, dict): errors.append("invalid comment"); continue
            require(set(c) == {"author", "score", "text"}, "invalid comment fields")
            require(isinstance(c.get("author"), str), "invalid comment author")
            require(c.get("score") is None or type(c.get("score")) is int, "invalid comment score")
            require(isinstance(c.get("text"), str) and len(c["text"]) <= 600, "invalid comment text")
    for p in doc["x"]:
        if not isinstance(p, dict): errors.append("X post must be an object"); continue
        require(set(p) == {"handle", "url", "created", "text", "isThread", "likes", "reposts", "replies"}, "invalid X fields")
        for k in ("handle", "url", "text"):
            require(isinstance(p.get(k), str), "X " + k + " must be a string")
        if not isinstance(p.get("url"), str): continue
        u = urlparse(p["url"])
        require(u.scheme == "https" and u.netloc == "x.com" and bool(re.fullmatch(r"/[A-Za-z0-9_]+/status/\d+", u.path)), "invalid X URL")
        require(p["url"] not in seen, "duplicate URL"); seen.add(p["url"])
        require(isinstance(p.get("text"), str) and len(p["text"]) <= 3000, "invalid X text")
        require(type(p.get("isThread")) is bool, "invalid isThread")
        for k in ("likes", "reposts", "replies"): require(number(p.get(k)), "invalid X " + k)
        timestamp(p.get("created"), "X created")
    for e in doc["errors"]:
        require(isinstance(e, dict) and set(e) == {"source", "message"} and all(isinstance(v, str) for v in e.values()), "invalid error entry")
    if not doc["reddit"] and not doc["x"]:
        require(bool(doc["errors"]), "empty collection must explain errors")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        errors = validate(json.loads(args.file.read_text()))
    except (OSError, ValueError):
        errors = ["cannot read valid JSON"]
    if errors:
        print("INVALID: " + "; ".join(errors)); return 1
    print("VALID"); return 0


if __name__ == "__main__":
    raise SystemExit(main())

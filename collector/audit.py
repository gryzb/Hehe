"""Check known secrets in files and Git without printing or passing them as argv."""
import argparse
import json
import os
import stat
import subprocess
from pathlib import Path
from urllib.parse import quote
from dotenv import dotenv_values


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--log-file',type=Path,action='append',default=[])
    parser.add_argument('--container')
    args=parser.parse_args();root=args.root.resolve();envfile=root/'.env'
    values=dotenv_values(envfile,interpolate=False)
    needles=[]
    for k in ['REDDIT_SESSION','TWITTER_AUTH_TOKEN','TWITTER_CT0']:
        if values.get(k):needles.extend([values[k].encode(),quote(values[k],safe='').encode()])
    if not needles:print('AUDIT_FAILED: no credentials available to check');return 1
    findings=[];checked=0
    def check(data,area):
        nonlocal checked
        checked+=1
        if any(n in data for n in needles):findings.append(area)
    for base,dirs,files in os.walk(root,followlinks=False):
        dirs[:]=[d for d in dirs if d not in ['.git','venv','__pycache__']]
        for name in files:
            p=Path(base)/name
            if p==envfile or p.is_symlink():continue
            with p.open('rb') as f:
                tail=b''
                while True:
                    chunk=f.read(1024*1024)
                    if not chunk:break
                    check(tail+chunk,'working-tree-or-log')
                    tail=chunk[-max(len(n) for n in needles):]
    def git(*cmd):return subprocess.check_output(['git','-c','safe.directory='+str(root),'-C',str(root),*cmd],stderr=subprocess.DEVNULL)
    for line in git('rev-list','--objects','--all').decode().splitlines():
        oid=line.split(' ',1)[0];kind=git('cat-file','-t',oid).decode().strip()
        if kind in ['blob','commit','tag']:check(git('cat-file',kind,oid),'git-history')
    for p in args.log_file:check(p.read_bytes(),'specified-log')
    if args.container:
        check(subprocess.check_output(['docker','inspect',args.container]),'docker-metadata')
        r=subprocess.run(['docker','logs',args.container],capture_output=True,check=True)
        check(r.stdout+r.stderr,'docker-logs')
    if git('ls-files','--','.env').strip():findings.append('tracked-env')
    if stat.S_IMODE(envfile.stat().st_mode)!=0o600:findings.append('env-permissions')
    print(json.dumps({'checkedChunksAndObjects':checked,'secretMatchesOutsideEnv':len(findings),'affectedAreas':sorted(set(findings))}))
    return 1 if findings else 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as exc:
        print('AUDIT_FAILED: '+type(exc).__name__)
        raise SystemExit(1)

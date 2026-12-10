"""Standalone paired VLM experiment. All run outputs go to a local directory."""
import argparse
import base64
import csv
import hashlib
import json
import os
import random
import statistics
import time
from collections import Counter
from pathlib import Path
from urllib.request import Request, urlopen

import jsonschema
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DATA = ROOT / "data/raw/vehide/validation/validation"
MODEL = "gemini-3.6-flash"
LABELS = ("supports", "contradicts", "insufficient_evidence")
VERIFY = """Assess only the stated proposition about visible condition. Use insufficient_evidence
when the relevant area or property cannot be assessed. A missing observation alone cannot
contradict a statement. Return JSON with verdict (supports, contradicts, or insufficient_evidence)
and reason (one specific visible observation or visibility limitation)."""
EXTRACT = """Describe clearly visible vehicle components, damage, intact features and limits of
visibility. Transcribe only observations about the vehicle. Omit identifiers. Return JSON with
observations, a nonempty array of objects with part, observation and visibility (strings).
Include ambiguities. Do not infer internal faults or accident cause."""


def read_csv(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))


def dump(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n')
    tmp.replace(path)


def approved_pairs(gold, photo=None):
    pairs = read_csv(HERE / 'review.csv')
    labels = read_csv(gold)
    if photo:
        pairs = [r for r in pairs if r['photo'] == photo]
        labels = [r for r in labels if r['photo'] == photo]
    expected = {r['pair']: (r['photo'], r['statement']) for r in pairs}
    if len(labels) != len(pairs) or {r['pair']: (r['photo'], r['statement']) for r in labels} != expected:
        raise ValueError('Gold must cover the exact frozen statements.')
    if Counter(r['verdict'] for r in labels) != Counter({k: len(pairs)//3 for k in LABELS}):
        raise ValueError('Expected a balanced set of adjudicated labels. Resolve ambiguous items before running.')
    if any(not r['visual_reason'].strip() for r in labels):
        raise ValueError('Each adjudicated verdict needs visible evidence or a visibility limitation.')
    return pairs, {r['pair']: r['verdict'] for r in labels}


def photo_part(p):
    path = DATA / p['name']
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != p['sha256']:
        raise ValueError('Frozen photo hash mismatch')
    with Image.open(path) as image:
        mime = Image.MIME[image.format]
    return {'inlineData': {'mimeType': mime, 'data': base64.b64encode(content).decode()}}


def request_model(parts, dest):
    if dest.exists():
        return json.loads(dest.read_text())
    url = f'https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent'
    body = {'contents': [{'role': 'user', 'parts': parts}],
            'generationConfig': {'responseMimeType': 'application/json'}}
    req = Request(url, data=json.dumps(body).encode(), headers={
        'Content-Type': 'application/json', 'x-goog-api-key': os.environ['GEMINI_API_KEY']})
    # Five requests per minute on the pilot's free tier. Cached reads incur no wait.
    time.sleep(12.2)
    start = time.perf_counter()
    with urlopen(req, timeout=120) as response:
        raw = json.load(response)
    record = {'seconds': time.perf_counter()-start, 'response': raw}
    dump(dest, record)
    return record


def parsed(record):
    parts = record['response']['candidates'][0]['content']['parts']
    return json.loads(''.join(p.get('text', '') for p in parts if not p.get('thought')))


def extract_evidence(p, record):
    obs = parsed(record)['observations']
    if not isinstance(obs, list) or not obs or any(not all(isinstance(o[k], str) and o[k].strip()
            for k in ('part','observation','visibility')) for o in obs):
        raise ValueError('Invalid visual observations')
    raw = record['response']
    rows = [{'evidence_id': f"ev-{p['id'].lower()}-{i}", 'source_type':'image',
             'source_ref':p['id'], 'claim':o['observation'], 'confidence':0.0,
             'attributes':{'part':o['part'], 'visibility':o['visibility'], 'sha256':p['sha256'],
                           'model':raw.get('modelVersion', MODEL), 'confidence_status':'unscored'}}
            for i,o in enumerate(obs,1)]
    item = json.loads((ROOT/'contracts/evidence-store.schema.json').read_text())['properties']['evidences']['items']
    for row in rows:
        jsonschema.validate(row, item)
    return rows


def run(args):
    pairs,_ = approved_pairs(args.gold, args.photo)
    photos = {p['id']:p for p in json.loads((HERE/'photos.json').read_text()) if p['id'] in {r['photo'] for r in pairs}}
    out=args.out / args.photo if args.photo else args.out
    out.mkdir(parents=True,exist_ok=True)
    # Bind reusable responses to these exact inputs, prompts, code and gold.
    fingerprint = hashlib.sha256(b''.join(p.read_bytes() for p in (
        Path(__file__), HERE/'photos.json', HERE/'review.csv')) + json.dumps(
            [r for r in read_csv(args.gold) if not args.photo or r['photo']==args.photo], sort_keys=True).encode()).hexdigest()
    lock = out/'run.json'
    if lock.exists() and json.loads(lock.read_text()) != fingerprint:
        raise ValueError('Use a fresh output directory for this experiment.')
    dump(lock,fingerprint)
    if (out/'grounding.csv').exists():
        return
    observations = {}
    for pid,p in photos.items():
        record=request_model([{'text':EXTRACT},photo_part(p)],out/f'extract-{pid}.json')
        observations[pid]=extract_evidence(p,record)
        dump(out/f'evidence-{pid}.json',observations[pid])
    jobs=[(arm,p) for arm in ('A','B','text') for p in pairs]
    random.Random(1729).shuffle(jobs)
    blind=[]
    for arm,p in jobs:
        prompt=VERIFY+'\nClaim statement: '+json.dumps(p['statement'])
        parts=[{'text':prompt}]
        if arm=='A':
            parts.append(photo_part(photos[p['photo']]))
        if arm=='B':
            parts.append({'text':'Use only these independent visual evidence records. Also return evidence_ids '
                          '(array of relevant supplied IDs).\n'+json.dumps(observations[p['photo']])})
        record=request_model(parts,out/f"{arm}-{p['pair']}.json")
        answer=parsed(record)
        if answer['verdict'] not in LABELS or not isinstance(answer['reason'],str) or not answer['reason'].strip():
            raise ValueError('Invalid answer for '+p['pair'])
        if arm=='B':
            ids=answer['evidence_ids']
            allowed={r['evidence_id'] for r in observations[p['photo']]}
            if not isinstance(ids,list) or not set(ids)<=allowed or (answer['verdict']!='insufficient_evidence' and not ids):
                raise ValueError('Invalid evidence citations for '+p['pair'])
        blind.append(dict(arm=arm,pair=p['pair'],photo=p['photo'],statement=p['statement'],
                          verdict=answer['verdict'],reason=answer['reason']))
    random.Random(37).shuffle(blind)
    dump(out/'grading-key.json',[r.pop('arm') for r in blind])
    with (out/'grounding.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['id',*blind[0],'grounded']);w.writeheader()
        for i,r in enumerate(blind): w.writerow(dict(id=i,**r,grounded=''))


def score(args):
    _,gold=approved_pairs(args.gold, args.photo)
    out=args.out / args.photo if args.photo else args.out
    sheet=read_csv(out/'grounding.csv')
    key=json.loads((out/'grading-key.json').read_text())
    if len(sheet)!=3*len(gold) or {int(r['id']) for r in sheet}!=set(range(3*len(gold))):
        raise ValueError('Incomplete grading sheet')
    for arm in ('A','B','text'):
        rows=[r for r in sheet if key[int(r['id'])]==arm]
        if {r['pair'] for r in rows}!=set(gold) or any(r['grounded'] not in ('yes','no') for r in rows):
            raise ValueError('Complete the blind grounding review')
        records=[json.loads((out/f"{arm}-{r['pair']}.json").read_text()) for r in rows]
        for r,rec in zip(rows,records):
            answer=parsed(rec)
            if (answer['verdict'],answer['reason'])!=(r['verdict'],r['reason']):
                raise ValueError('Grading row differs from saved prediction')
        latency=[rec['seconds'] for rec in records]
        extra={}
        if arm=='B':
            extra={r['photo']:json.loads((out/f"extract-{r['photo']}.json").read_text()) for r in rows}
        all_calls=records+list(extra.values())
        usage=[rec['response']['usageMetadata'] for rec in all_calls]
        cached=sum(u.get('cachedContentTokenCount',0) for u in usage)
        cost=(sum(u['promptTokenCount'] for u in usage)-cached)*args.input_rate
        cost+=cached*args.cached_rate
        cost+=sum(u.get('candidatesTokenCount',0)+u.get('thoughtsTokenCount',0) for u in usage)*args.output_rate
        print(json.dumps(dict(arm=arm,pairs=len(rows),correct=sum(r['verdict']==gold[r['pair']] for r in rows),
            grounded=sum(r['grounded']=='yes' for r in rows),
            correct_and_grounded=sum(r['grounded']=='yes' and r['verdict']==gold[r['pair']] for r in rows),
            false_contradictions=sum(r['verdict']=='contradicts' and gold[r['pair']]!='contradicts' for r in rows),
            false_contradictions_insufficient=sum(r['verdict']=='contradicts' and gold[r['pair']]=='insufficient_evidence' for r in rows),
            calls=len(all_calls),median_verification_seconds=statistics.median(latency),
            median_cold_seconds=statistics.median(t+(extra[r['photo']]['seconds'] if extra else 0)
                                                 for t,r in zip(latency,rows)),
            amortized_seconds_per_pair=sum(rec['seconds'] for rec in all_calls)/len(rows),
            estimated_usd=cost/1_000_000)))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='action',required=True)
    for mode in ('run','score'):
        cmd=commands.add_parser(mode)
        cmd.add_argument('--photo', choices=('P01','P02','P03','P04'), help='Deadline pilot, one complete photo per run')
        cmd.add_argument('--gold',type=Path,required=True)
        cmd.add_argument('--out',type=Path,required=True)
        if mode=='score':
            for rate in ('input','cached','output'):
                cmd.add_argument('--'+rate+'-rate',type=float,required=True,help='USD per million tokens')
    args=parser.parse_args()
    (run if args.action=='run' else score)(args)

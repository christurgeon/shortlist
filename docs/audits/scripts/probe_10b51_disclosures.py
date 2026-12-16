"""One-off: base rate of Reg S-K Item 408 (10b5-1 plan) disclosures, via inline-XBRL ecd: tags.
Drop rule (set before the run): drop the idea if < ~10% of names show any adoption or
termination in the last 12 months, or if terminations almost never occur.
Run from the repo root: `uv run python <this> [N]` fetches (N = pilot size), then `... summary`."""
import json, os, re, sys, time
from collections import Counter
from datetime import date
from pathlib import Path
import httpx
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from shortlist.env import load_env
from shortlist.edgar.sec_throttle import SecThrottle
from shortlist.edgar.cik_tickers import load_raw_company_tickers
from shortlist.backtest.universe import load_universe

OUT = Path(".cache/probe_10b51_disclosures")  # run from the repo root
OUT.mkdir(parents=True, exist_ok=True)
SINCE = "2025-12-15"
MAX_BYTES = 40_000_000
TAG = re.compile(r'(<ix:nonNumeric[^>]*?name="ecd:(\w+)"[^>]*>)(.*?)</ix:nonNumeric>', re.S | re.I)
FMT = re.compile(r'format="[^"]*?fixed-(true|false)"', re.I)
FLAGS = ("Rule10b51ArrAdoptedFlag", "Rule10b51ArrTrmntdFlag", "NonRule10b51ArrAdoptedFlag", "NonRule10b51ArrTrmntdFlag")
STRIP = re.compile(r"<[^>]+>")

def main(limit=None):
    load_env(); ident = os.environ["SEC_IDENTITY"]
    thr = SecThrottle(); hdr = {"User-Agent": ident, "Accept-Encoding": "gzip, deflate"}
    raw = load_raw_company_tickers(ident, cache_dir=str(OUT / "tickers"))
    t2c = {v["ticker"].upper(): int(v["cik_str"]) for v in raw.values()}
    syms = sorted(set(load_universe("largecap")) | set(load_universe("smallmid")))
    if limit: syms = syms[:limit]
    recs = []; done = OUT / ("pilot.jsonl" if limit else "records.jsonl")
    seen = {json.loads(l)["acc"] for l in done.read_text().splitlines()} if done.exists() else set()
    with httpx.Client(headers=hdr, timeout=60, follow_redirects=True) as cl, done.open("a") as fh:
        for s in syms:
            cik = t2c.get(s.replace(".", "-"))
            if cik is None: print("no CIK", s, flush=True); continue
            thr("probe"); r = cl.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
            if r.status_code != 200: print("subm", s, r.status_code, flush=True); continue
            f = r.json()["filings"]["recent"]
            for form, fd, acc, doc in zip(f["form"], f["filingDate"], f["accessionNumber"], f["primaryDocument"]):
                if form not in ("10-Q", "10-K") or fd < SINCE or acc in seen: continue
                url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}"
                for k in range(3):
                    thr("probe")
                    try:
                        resp = cl.get(url)
                    except httpx.HTTPError as e:
                        time.sleep(5 * (k + 1)); continue
                    if resp.status_code in (429, 503):
                        print("BACKOFF", resp.status_code, flush=True); time.sleep(30 * (k + 1)); continue
                    break
                else:
                    print("fail", s, acc, flush=True); continue
                if resp.status_code != 200: print("doc", s, acc, resp.status_code, flush=True); continue
                html = resp.text[:MAX_BYTES]
                tags = Counter(); names, adopt, term = set(), [], []; flags = Counter()
                for open_tag, name, val in TAG.findall(html):
                    if name in FLAGS:
                        m = FMT.search(open_tag)
                        flags[f"{name}={m.group(1).lower() if m else STRIP.sub('', val).strip()[:20]}"] += 1
                    v = STRIP.sub("", val).strip(); tags[name] += 1
                    if name == "TrdArrIndName": names.add(v)
                    if name == "TrdArrAdoptionDate": adopt.append(v)
                    if name == "TrdArrTerminationDate": term.append(v)
                txt_408 = bool(re.search(r"10b5-1", html, re.I))
                rec = dict(sym=s, form=form, fd=fd, acc=acc, n_ecd=sum(tags.values()), tags=dict(tags),
                           names=sorted(names), flags=dict(flags), adopt=adopt, term=term, mentions_10b51=txt_408, kb=len(resp.content)//1024)
                fh.write(json.dumps(rec) + "\n"); fh.flush()
                print(s, form, fd, "ecd", rec["n_ecd"], "people", len(names), "adopt", len(adopt), "term", len(term), dict(flags), flush=True)
    print("requests", thr.counts)

def summarize(path):
    from collections import defaultdict
    recs = [json.loads(l) for l in open(path)]
    by = defaultdict(list)
    for r in recs: by[r["sym"]].append(r)
    def t(r, k): return r["flags"].get(f"{k}=true", 0)
    for u in ("largecap", "smallmid"):
        syms = [s for s in load_universe(u) if s in by]
        fil = [r for s in syms for r in by[s]]
        cov = sum(1 for r in fil if r["n_ecd"] > 0)
        ad = [s for s in syms if any(t(r, "Rule10b51ArrAdoptedFlag") or t(r, "NonRule10b51ArrAdoptedFlag") for r in by[s])]
        te = [s for s in syms if any(t(r, "Rule10b51ArrTrmntdFlag") or t(r, "NonRule10b51ArrTrmntdFlag") for r in by[s])]
        anyp = [s for s in syms if any(r["names"] for r in by[s])]
        nf_ad = sum(1 for r in fil if t(r, "Rule10b51ArrAdoptedFlag") or t(r, "NonRule10b51ArrAdoptedFlag"))
        nf_te = sum(1 for r in fil if t(r, "Rule10b51ArrTrmntdFlag") or t(r, "NonRule10b51ArrTrmntdFlag"))
        print(f"\n{u}: {len(syms)} names, {len(fil)} filings, ecd-tagged {cov}/{len(fil)}")
        print(f"  names with any named arrangement: {len(anyp)} ({len(anyp)/len(syms):.0%})")
        print(f"  names with >=1 adoption: {len(ad)} ({len(ad)/len(syms):.0%}); filings {nf_ad}/{len(fil)}")
        print(f"  names with >=1 termination: {len(te)} ({len(te)/len(syms):.0%}); filings {nf_te}/{len(fil)}")
        print(f"  terminating names: {sorted(te)}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["summary"]:
        summarize(OUT / "records.jsonl")
    else:
        main(int(sys.argv[1]) if len(sys.argv) > 1 else None)

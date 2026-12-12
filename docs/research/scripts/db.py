import sqlite3,csv,sys
D='/home/user/hackerrank-orchestrate-december26/dataset/'
def conn():
    c=sqlite3.connect(':memory:')
    for n in ['ab_tests','ad_limits','ads','case_scopes','delivery_report','outcome_reports','secondary_reports','video_segment_metrics']:
        c.execute(f"attach '{D}{n}.sqlite' as {n}_db")
        c.execute(f"create temp view {n} as select * from {n}_db.{n}")
    for fn,t in [('marketing_requests.csv','req'),('sample_marketing_requests.csv','sreq'),('sample_output.csv','sout')]:
        rows=list(csv.DictReader(open(D+fn)))
        cols=list(rows[0].keys())
        c.execute(f"create temp table {t} ({','.join(cols)})")
        c.executemany(f"insert into {t} values ({','.join('?'*len(cols))})",[tuple(r[k] for k in cols) for r in rows])
    c.execute("create temp view allreq as select *, 0 as is_sample from req union all select *, 1 from sreq")
    c.execute("create temp view cd as select r.case_id, r.as_of, r.is_sample, r.campaign_id req_campaign, s.eligible, s.max_spend_usd smax, d.* from allreq r join case_scopes s on s.case_id=r.case_id join delivery_report d on d.scope_id=s.scope_id")
    return c
def q(sql,*a,limit=50):
    c=conn() if not hasattr(q,'c') else q.c
    q.c=c
    cur=c.execute(sql,a)
    if cur.description is None: return
    cols=[d[0] for d in cur.description]
    rows=cur.fetchall()
    print(' | '.join(cols))
    for r in rows[:limit]: print(' | '.join(str(x) for x in r))
    if len(rows)>limit: print(f'... {len(rows)} rows')
    return rows
if __name__=='__main__':
    q(sys.argv[1],limit=int(sys.argv[2]) if len(sys.argv)>2 else 50)

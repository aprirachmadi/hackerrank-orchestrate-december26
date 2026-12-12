import sys; sys.path.insert(0,'/tmp/claude-0/s/817726826738/scratchpad/research/scripts')
from db import q
cid=sys.argv[1]
q("select * from req where case_id=? union all select * from sreq where case_id=?",cid,cid)
print('--scopes'); q("select * from case_scopes where case_id=?",cid)
print('--deliveries'); q("select d.*, a.ad_source, a.campaign_id, a.cta from delivery_report d join ads a using(ad_id) where scope_id in (select scope_id from case_scopes where case_id=?) order by scope_id, ad_id",cid,limit=200)
dl="(select delivery_id from delivery_report where scope_id in (select scope_id from case_scopes where case_id=?))"
print('--outcomes'); q(f"select * from outcome_reports where delivery_id in {dl} order by delivery_id,event,reported_on",cid,limit=300)
print('--secondary'); q(f"select * from secondary_reports where delivery_id in {dl} order by delivery_id,metric,reported_on",cid,limit=300)
print('--limits'); q("select * from ad_limits where scope_id in (select scope_id from case_scopes where case_id=?)",cid,limit=100)
print('--ab'); q(f"select comparison_id,arm_id,delivery_id,reported_on,substr(changed_element,1,200) from ab_tests where delivery_id in {dl}",cid)
print('--video'); q(f"select * from video_segment_metrics where delivery_id in {dl}",cid,limit=100)

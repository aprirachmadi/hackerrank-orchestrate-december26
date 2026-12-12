import pandas as pd, re, collections, json, sys
fam = [
 ('F_fixed_booking_options', r'signed media plan offers three fixed booking options'),
 ('F_worst_case_audit', r'worst-case rate'),
 ('F_new_creative_brief', r'needs a brief for one new'),
 ('F_test_quote_deadline', r'(price the test and decide whether both arms|signed quote, with the setup|signed production note and say whether both arms|have a result by that review|signed test inventory|by the February 25 readout)'),
 ('F_language_credit', r'credit to the translation'),
 ('F_ab_reconstruct', r'(Reconcile the assignment audit|Reconstruct the assigned-arm readout|household eligibility audit to specify any rerun|two delivery blocks behind the reported caption lift|reconstruct the opening-line experiment|Use the completed comparison and the latest returns review)'),
 ('F_signoff_creative_fit', r'(signed placement note|placement approval\?|actual art|sign-off|signed creative and destination|signed render|first seconds|current placement note|inventory-approved product card|signed conditions|production rule|final pickup availability note|latest placement approval)'),
 ('F_rollout_test_slot', r'Assess a separate test slot'),
 ('F_live_today_ab', r'Decide what can go live today and cite'),
 ('F_block_maxout', r'Book at most one complete block'),
 ('F_reservation_netvalue', r'reservations are full-budget alternatives'),
 ('F_product_lead_netvalue', r'Which product should lead\?'),
 ('F_shared_cap', r'shared cap covers'),
 ('F_split_draft_question', r'How should we split \$\d+ across the two approved markets'),
 ('F_audit_rate', r'The audited rate must be at least'),
 ('F_deck_credits', r'Which version should we fund, where, and how much\?'),
 ('F_creative_earns', r'Which creative earns the next \$'),
 ('F_single_edit_claim', r'What can we claim and where could we repeat it\?'),
 ('F_commit_last_minN', r'Require at least \d+ confirmed outcomes before funding an unproven option'),
 ('F_past_report_benchmark', r'A past campaign report looks stronger'),
 ('F_peer_engagement_target', r'to set an engagement target for the next creative test'),
 ('F_breakdown_matters', r'Explain which breakdown matters'),
 ('F_disappointing_launch', r'after a disappointing launch'),
 ('F_additional_spend_cutoff', r'Which additional spend can we actually use'),
 ('F_funnel_disagree', r'and the final result disagree'),
 ('F_ab_apply_edit', r'Can the team apply the proposed creative edit in'),
 ('F_placement_review_visible', r'Which existing ad can we fund under the placement review'),
 ('F_signed_reconciliation', r'signed seven-day reconciliation'),
]
d=pd.read_csv(sys.argv[1] if len(sys.argv)>1 else 'dataset/marketing_requests.csv')
res=[]
for r in d.itertuples():
    hits=[n for n,p in fam if re.search(p,r.question)]
    res.append((r.case_id, hits[0] if hits else 'UNCLASSIFIED', hits))
d['family']=[x[1] for x in res]; d['hits']=[x[2] for x in res]
c=d.family.value_counts(); print(c.to_string())
print('multi', sum(len(h)>1 for h in d.hits)); print(collections.Counter(tuple(h) for h in d.hits if len(h)>1))
d.to_csv('/tmp/claude-0/s/817726826738/scratchpad/research/'+('fam_sample.csv' if len(sys.argv)>1 else 'fam.csv'),index=False)

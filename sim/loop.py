"""Scanner snapshot wiring and evidence checks; never promotes live parameters."""
import numpy as np


def correlation_dial(now,calm,stress):
    now,calm,stress = map(lambda x:np.asarray(x,float),(now,calm,stress))
    if now.shape!=calm.shape or now.shape!=stress.shape or not all(np.isfinite(x).all() for x in (now,calm,stress)):
        raise ValueError('Correlation snapshots must align and be finite')
    difference = stress-calm
    norm = float((difference*difference).sum())
    return float(np.clip(((now-calm)*difference).sum()/norm,0,1)) if norm else 0.


def scenario_state(similarity,signpost_days=None):
    if not 0<=similarity<=1:
        raise ValueError('Similarity must be in [0,1]')
    if similarity>=.7:
        return 'live'
    if similarity>=.5 or (signpost_days is not None and 0<=signpost_days<=20):
        return 'rising'
    return 'dormant'


def robust_score(expectancies,similarities=None):
    x = np.asarray(expectancies,float)
    if not len(x) or not np.isfinite(x).all():
        raise ValueError('Need finite expectancies')
    if similarities is not None:
        w = np.asarray(similarities,float)
        if w.shape!=x.shape or (w<0).any() or not np.isfinite(w).all() or w.sum()<=0:
            raise ValueError('Invalid similarities')
    return .5*float(np.average(x,weights=similarities))+.5*float(x.min())


def promotion_review(champion,challenger,heldout_champion,heldout_challenger,changes,owner_approved=False):
    if len(champion)!=len(challenger) or len(heldout_champion)!=len(heldout_challenger):
        raise ValueError('Champion/challenger cases must align')
    evidence = len(champion)>=30 and len(heldout_champion)>=6 and changes==1
    better = bool(evidence and np.mean(challenger)>np.mean(champion) and np.mean(heldout_challenger)>np.mean(heldout_champion))
    return {'evidence_sufficient':evidence,'challenger_better':better,'eligible':better and owner_approved,
            'action':'OWNER REVIEW ONLY; simulator does not change the live baseline'}


def focus_board(setups,templates,claims=()):
    eligible = [row for row in setups if row.get('grade') in ('PASS','HALF RISK') and row.get('trap_margin',0)>0]
    eligible.sort(key=lambda row:row['robust_score'],reverse=True)
    return {'ranked_setups':eligible,'templates':templates,
            'ledger_alerts':[c for c in claims if c.get('status') in ('weakening','broken')]}

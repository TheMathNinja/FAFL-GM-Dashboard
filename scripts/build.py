"""FAFL 2026 playoff forecast. Run from the repository root."""
if __package__:
    from .mfl_budget import guarded_open
else:
    from mfl_budget import guarded_open
import argparse,json,html,os,time,urllib.request
from datetime import date,datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from nfl_teams import provider_team
import numpy as np
import pandas as pd
import quarterly_bonus as shared
from rules import fafl_outcomes,rank_field,orderkeys
from weekly_system import calculate_elo,calculate_bonus_games

ROOT=Path(__file__).resolve().parents[1]
from football_season import current_season
SEASON=current_season()
FEATURES=['current_pot','prior_ap','prior_pot']

def pool_unstarted_quarter_bonus(bonus_prob,through_week,league_total=16.):
 """Pool interchangeable unplayed-quarter estimates without changing totals."""
 labels=[f'Q{i} Bonus Game' for i in range(1,5)]
 starts=[1,4,7,10]
 result={key:np.asarray(value,dtype=float).copy() for key,value in bonus_prob.items()}
 before=np.column_stack([result[label] for label in labels])
 if not np.isfinite(before).all() or before.shape[1]!=4:raise ValueError('Invalid quarterly Bonus Game probabilities')
 pooled=[i for i,start in enumerate(starts) if start>through_week]
 after=before.copy()
 if len(pooled)>1:
  shared=after[:,pooled].mean(1)
  after[:,pooled]=shared[:,None]
 if pooled and not np.allclose(after[:,pooled].sum(1),before[:,pooled].sum(1),atol=1e-12,rtol=0):
  raise ValueError('Pooling changed a team Bonus Game total')
 if not np.allclose(after.sum(0),league_total,atol=1e-9,rtol=0):
  raise ValueError('Quarterly Bonus Games do not have the required league total')
 for i,label in enumerate(labels):result[label]=after[:,i]
 return result

def export(kind,year=SEASON,**params):
 from urllib.parse import urlencode
 url=f'https://api.myfantasyleague.com/{year}/export?'+urlencode(dict(TYPE=kind,L='22686',JSON=1,**params))
 for attempt in range(3):
  try:
   request=urllib.request.Request(url,headers={'User-Agent':'FAFL-GM-Dashboard/1.0 (league 22686)'})
   with guarded_open(urllib.request.urlopen, request,timeout=60) as response:result=json.load(response)
   if kind not in result:raise ValueError(f'MFL {kind} response missing required payload')
   return result[kind]
  except Exception:
   if attempt==2:raise
   time.sleep(2**attempt)

def completed_week(today=None):
 from football_season import EASTERN, correction_dates
 today=today or datetime.now(EASTERN).date()
 return sum(today >= due-timedelta(days=2) for due in correction_dates(SEASON).values())

def historical():
 d=pd.read_csv(ROOT/'data/historical_weekly.csv',dtype={'franchise_id':str,'division':str,'conference':str})
 d.franchise_id=d.franchise_id.str.zfill(4)
 return d

def prior_features(history,links):
 ap=history[history.week.between(9,17)].groupby(['season','franchise_id']).allplay.mean().rename('prior_ap')
 pot=history[history.week.between(12,14)].groupby(['season','franchise_id']).potential.mean().rename('prior_pot')
 prior=pd.concat([ap,pot],axis=1).reset_index().rename(columns={'franchise_id':'previous_id'})
 prior.season+=1
 return links.merge(prior,on=['season','previous_id'],how='left')

def load_links():
 links=pd.concat([pd.read_csv(ROOT/'data'/name,dtype={'franchise_id':str,'previous_id':str}) for name in ['predecessors.csv']+[f'predecessors_{y}.csv' for y in range(2026,SEASON+1)]],ignore_index=True)
 for c in ['franchise_id','previous_id']:links[c]=links[c].str.zfill(4)
 if links.duplicated(['season','franchise_id']).any():raise ValueError('Duplicate predecessor mapping')
 return links

def fit_means(history,current,year,week,links,train_years=None,excluded_years=None):
 """Fit both remaining-PPG targets on earlier seasons only; impute from training."""
 if train_years is None:train_years=sorted(history.loc[(history.season<year)&(history.season>=2021),'season'].unique())
 prior_history=history[history.season<year] if excluded_years is None else history[~history.season.isin(excluded_years)]
 hist=history[history.season.isin(train_years)&(history.week<=12)]
 seen=hist[hist.week<=week].groupby(['season','franchise_id']).potential.mean().rename('current_pot')
 rest=hist[hist.week>week].groupby(['season','franchise_id']).agg(target=('points','mean'),target_pot=('potential','mean'))
 prior=prior_features(prior_history,links)
 train=pd.concat([seen,rest],axis=1).reset_index().merge(prior,on=['season','franchise_id'],how='left')
 test=current.groupby('franchise_id').potential.mean().rename('current_pot').reset_index();test['season']=year
 test=test.merge(prior,on=['season','franchise_id'],how='left').sort_values('franchise_id')
 if len(train)<32 or len(test)!=32:raise ValueError('Insufficient model training/current teams')
 x=train[FEATURES].to_numpy();z=test[FEATURES].to_numpy();mean=np.nanmean(x,axis=0)
 if not np.isfinite(mean).all():raise ValueError('Missing training feature')
 x=np.where(np.isnan(x),mean,x);z=np.where(np.isnan(z),mean,z);sd=x.std(0);sd[sd==0]=1
 X=np.column_stack([np.ones(len(x)),(x-mean)/sd]);Z=np.column_stack([np.ones(len(z)),(z-mean)/sd])
 beta=np.linalg.lstsq(X.T@X,X.T@train[['target','target_pot']].to_numpy(),rcond=None)[0]
 pred=Z@beta;pred[:,0]=np.maximum(pred[:,0],0);pred[:,1]=np.maximum(pred[:,1],pred[:,0])
 return pred,dict(training_rows=len(train),training_years=sorted(int(y) for y in train.season.unique()),features=FEATURES,coefficients=beta.tolist(),feature_means=mean.tolist(),feature_sd=sd.tolist())

def write_postseason_gotw_points(history,regular,week):
 if not 12 <= week < 17 or set(regular.week) != set(range(1,13)):
  raise ValueError('Expected complete regular-season data for postseason GoTW')
 ids=sorted(regular.franchise_id.unique())
 if len(ids)!=32 or regular.duplicated(['week','franchise_id']).any() or len(regular)!=384:
  raise ValueError('Incomplete or duplicated regular-season franchises')
 predicted,_=fit_means(history,regular,SEASON,11,load_links())
 means=np.maximum(0,predicted[:,0]-predicted[:,0].mean()+float(regular.points.mean()))
 if not np.isfinite(means).all():raise ValueError('Nonfinite postseason point estimate')
 pd.DataFrame(dict(season=SEASON,through_week=week,target_week=week+1,
     franchise_id=ids,projected_points=means,
     model='FAFL Playoff Picture team-scoring regression (Week 11 fit)')).to_csv(
         ROOT/'data/postseason_gotw_points.csv',index=False)


def strength_uncertainty(history,year,week,links):
 """Historical held-out-season mean error, net of weekly noise; no extra taper."""
 if week>=12:return 0.0
 hist=history[history.season<year]
 seasons=tuple(sorted(hist.loc[(hist.season>=2021)&(hist.week==12),'season'].unique()))
 if len(seasons)<2:return 0.0
 errors=[];noise=[]
 for held in seasons:
  train=tuple(y for y in seasons if y!=held)
  current=hist[(hist.season==held)&(hist.week<=week)]
  means,_=fit_means(hist,current,held,week,links,train,(held,))
  actual=hist[(hist.season==held)&hist.week.between(week+1,12)].groupby('franchise_id').points.mean().sort_index().to_numpy()
  if len(actual)!=32:raise ValueError('Incomplete strength-uncertainty history')
  error=actual-means[:,0];errors.extend(error-error.mean())
  past=hist[hist.season.isin(train)&(hist.week<=12)].groupby(['season','franchise_id']).points.std().to_numpy()
  observed=current.groupby('franchise_id').points.std().to_numpy() if week>1 else np.array([])
  sigma=np.mean(np.concatenate([past,observed]));noise.append(sigma**2/(12-week))
 return float(np.sqrt(max(0,np.mean(np.square(errors))*32/31-np.mean(noise))))

def draw_future_points(rng,mu,sigma,strength_sd,n_sims,remaining_weeks):
 weekly=rng.normal(size=(n_sims,remaining_weeks,len(mu)))*sigma
 # One offset per team per simulation, retained for every remaining week.
 offset=rng.normal(size=(n_sims,1,len(mu)))*strength_sd
 # MFL reports league scores to one decimal. Preserve that scoring lattice so
 # simulated ties occur naturally and receive the league's half-win credit.
 return np.round(np.maximum(0,mu[None,None,:]+weekly+offset),1)

def playoff_swing_rows(qualified,future,opp,meta,week,seeds=None):
 """Estimate next-week playoff-odds swings from the forecast's existing draws."""
 if week>=12 or future.shape[1]==0:return []
 if seeds is None:raise ValueError('Conditional seed swing requires simulation seeds')
 if np.asarray(seeds).shape!=qualified.shape or ((np.asarray(seeds)[qualified]<1)|(np.asarray(seeds)[qualified]>7)).any():raise ValueError('Invalid qualifying playoff seeds')
 seeds=np.where(qualified,seeds,8)
 if seeds.shape!=qualified.shape or not np.isfinite(seeds).all() or ((seeds<1)|(seeds>8)).any():raise ValueError('Invalid conditional playoff seeds')
 rows=[]
 for a in range(len(meta)):
  b=int(opp[week,a])
  if a>=b:continue
  a_win=future[:,0,a]>future[:,0,b];b_win=future[:,0,b]>future[:,0,a]
  if min(int(a_win.sum()),int(b_win.sum()))<100:raise ValueError('Insufficient conditional playoff samples')
  a_if_win=float(qualified[a_win,a].mean()*100);a_if_loss=float(qualified[b_win,a].mean()*100)
  b_if_win=float(qualified[b_win,b].mean()*100);b_if_loss=float(qualified[a_win,b].mean()*100)
  a_seed_win=float(seeds[a_win,a].mean());a_seed_loss=float(seeds[b_win,a].mean())
  b_seed_win=float(seeds[b_win,b].mean());b_seed_loss=float(seeds[a_win,b].mean())
  rows.append(dict(
   season=SEASON,through_week=week,target_week=week+1,
   team_a_id=meta[a]['id'],team_a=meta[a]['name'],team_b_id=meta[b]['id'],team_b=meta[b]['name'],
   team_a_playoff_if_win=a_if_win,team_a_playoff_if_loss=a_if_loss,
   team_b_playoff_if_win=b_if_win,team_b_playoff_if_loss=b_if_loss,
   team_a_swing=abs(a_if_win-a_if_loss),team_b_swing=abs(b_if_win-b_if_loss),
   combined_swing=abs(a_if_win-a_if_loss)+abs(b_if_win-b_if_loss),
   team_a_seed_if_win=a_seed_win,team_a_seed_if_loss=a_seed_loss,
   team_b_seed_if_win=b_seed_win,team_b_seed_if_loss=b_seed_loss,
   team_a_seed_swing=abs(a_seed_win-a_seed_loss),team_b_seed_swing=abs(b_seed_win-b_seed_loss),
   combined_seed_swing=abs(a_seed_win-a_seed_loss)+abs(b_seed_win-b_seed_loss),non_playoff_seed=8,
   team_a_win_samples=int(a_win.sum()),team_b_win_samples=int(b_win.sum())))
 return rows

def fetch_current(week):
 league=export('league');schedule=export('schedule');players=export('players')['player']
 positions={p['id']:p['position'] for p in players}
 divmap={d['id']:d['conference'] for d in league['divisions']['division']}
 meta=sorted(league['franchises']['franchise'],key=lambda f:f['id']);ids=[f['id'] for f in meta]
 # MFL can extend its scheduling boundary during the postseason.
 # The model's regular season is always the first 12 weeks.
 mfl_boundary=int(league['lastRegularSeasonWeek'])
 if len(ids)!=32 or len(set(ids))!=32 or not 12<=mfl_boundary<=17:
  raise ValueError('Unexpected FAFL structure')
 opp=np.full((12,32),-1,int);home=np.zeros((12,32),bool)
 for w in schedule['weeklySchedule']:
  k=int(w['week'])-1
  if k not in range(12):continue
  for game in w['matchup']:
   a,b=[ids.index(f['id']) for f in game['franchise']];opp[k,a]=b;opp[k,b]=a
   for f in game['franchise']:home[k,ids.index(f['id'])]=int(f.get('isHome','0'))==1
 if (opp<0).any():raise ValueError('Incomplete regular-season schedule')
 rows=[]
 for w in range(1,week+1):
  result=export('weeklyResults',W=w)
  franchises={f['id']:f for game in result.get('matchup',[]) for f in game['franchise']}
  franchises.update({f['id']:f for f in result.get('franchise',[])})
  franchises.pop('BYE',None)
  if set(franchises)!=set(ids):raise ValueError(f'Unexpected Week {w} franchise coverage')
  for game in [dict(franchise=list(franchises.values()))]:
   for f in game['franchise']:
    starters=[p for p in f.get('player',[]) if p['status']=='starter']
    if not starters:raise ValueError(f'Missing Week {w} lineup')
    actual=float(f['score']);potential=float(f['opt_pts'])
    if abs(sum(float(p.get('score',0)) for p in starters)-actual)>.011:raise ValueError('Lineup total differs from MFL score')
    if any(p['id'] not in positions for p in starters):raise ValueError('Missing starter position')
    defense=sum(float(p.get('score',0)) for p in starters if positions[p['id']] in ['DT','DE','LB','CB','S'])
    if potential+.011<actual:raise ValueError('Potential below actual scoring')
    rows.append(dict(season=SEASON,week=w,franchise_id=f['id'],points=actual,potential=potential,off=actual-defense,deff=defense))
 current=pd.DataFrame(rows)
 if len(current)!=32*week or current.duplicated(['week','franchise_id']).any():raise ValueError('Incomplete current results')
 return meta,divmap,opp,home,current

DEFAULT_SIMULATIONS = shared.DEFAULT_SIMULATIONS


def forecast(history,current,meta,divmap,opp,home,week,n_sims=DEFAULT_SIMULATIONS):
 ids=[f['id'] for f in meta];conf=[np.array([i for i,f in enumerate(meta) if divmap[f['division']]==c]) for c in ['00','01']]
 div=[np.array([i for i,f in enumerate(meta) if f['division']==d]) for d in sorted(divmap)]
 assert all(len(x)==16 for x in conf) and all(len(x)==4 for x in div)
 actual=current.pivot(index='week',columns='franchise_id',values='points')[ids].to_numpy()
 pot=current.pivot(index='week',columns='franchise_id',values='potential')[ids].to_numpy()
 today=fafl_outcomes(actual[None],pot[None],opp[:week],conf,div)
 details={'training_years':list(range(2021,SEASON))}
 scores=actual[None];potentials=pot[None];swing=[];quarterly=None
 if week==12:
  q,dw,seed,wins,ap,credits=today;mu=actual.mean(0);pmu=pot.mean(0)
 else:
  quarterly=shared.forecast(ROOT,current,'FAFL',SEASON,week,n_sims)
  mu=quarterly['mu'];sigma=quarterly['sigma'];tau=quarterly['tau'];details=dict(quarterly['model'])
  shared_order=[quarterly['ids'].index(t) for t in ids]
  mu=np.asarray(quarterly['mu']).mean(0)[shared_order]
  future=quarterly['native_future'][:,:,shared_order]
  weekly_projected_scores=future.mean(axis=0)
  shared_credits=quarterly['quarterly_credits'][:,:,shared_order]
  details['quarterly_bonus_model']=quarterly['model']
  scores=np.concatenate([np.broadcast_to(actual,(n_sims,week,32)),future],axis=1)
  potentials=np.concatenate([np.broadcast_to(pot,(n_sims,week,32)),quarterly['future_potential'][:,:,shared_order]],axis=1)
  pmu=quarterly['future_potential'][:,:,shared_order].mean((0,1))
  q,dw,seed,wins,ap,credits=fafl_outcomes(scores,potentials,opp,conf,div,quarterly_credits=shared_credits,reg_season_credits=quarterly['reg_season_credits'][:,shared_order])
  swing_started=time.perf_counter()
  swing=playoff_swing_rows(q,future,opp,meta,week,seed)
  details['playoff_swing_runtime_seconds']=round(time.perf_counter()-swing_started,3)
  details['weekly_sigma']=float(sigma)
  details['strength_uncertainty']={'model':details.get('strength_uncertainty','matched_prior_forward_errors_normal_persistent'),'sd':tau,'multiplier':1.0}
 final_points=actual.sum(0)+(12-week)*mu;final_pot=pot.sum(0)+(12-week)*pmu
 projected_q,projected_dw,projected=rank_field(wins.mean(0)[None],ap.mean(0)[None],final_points[None],final_pot[None],credits.mean(0)[None],opp,conf,div)
 ap_week=((scores[:,:,:,None]>scores[:,:,None,:]).sum(-1)+.5*((scores[:,:,:,None]==scores[:,:,None,:]).sum(-1)-1))
 bonus_specs=[('Q1 Bonus Game',0,3),('Q2 Bonus Game',3,6),('Q3 Bonus Game',6,9),('Q4 Bonus Game',9,12),('Regular Season Bonus Game',0,12)]
 bonus_prob={}
 completed_bonus_details={}
 for label,a,b in bonus_specs:
  order=orderkeys(-ap_week[:,a:b].sum(1),-scores[:,a:b].sum(1),-potentials[:,a:b].sum(1))
  bonus=np.zeros((len(scores),32));rr=np.arange(len(scores))[:,None]
  bonus[rr,order[:,:15]]=1;bonus[rr,order[:,15:17]]=.5
  bonus_prob[label]=bonus.mean(0)
  if b<=week:
   ranks=np.empty(32,dtype=int);ranks[order[0]]=np.arange(1,33)
   completed_bonus_details[label]=(ap_week[0,a:b].sum(0),ranks)
 if quarterly is not None:
  for label,a,b in bonus_specs:
   prob=quarterly['events']['All-Season' if label.startswith('Regular Season') else label.split()[0]]['probabilities'][shared_order]
   bonus_prob[label]=prob[:,2]+.5*prob[:,1]
 # Fully unplayed quarters are exchangeable. Pool their displayed Monte Carlo
 # estimates, preserving every team's combined expected Bonus Games exactly.
 # Season outcomes and playoff probabilities retain their original simulations.
 # Forecast-week bye losses make unplayed quarters non-exchangeable.
 # Keep each quarter's own shared-trajectory marginal probabilities.
 if not np.isclose(bonus_prob['Regular Season Bonus Game'].sum(),16,atol=1e-9):
  raise ValueError('Regular Season Bonus Game does not have 16 adjusted wins')
 def team_logo(f):
  abbr=f['abbrev'];slug=provider_team(abbr,'espn').lower()
  return f'https://a.espncdn.com/i/teamlogos/nfl/500/{slug}.png'
 actual_ap=((actual[:,:,None]>actual[:,None,:]).sum(-1)+.5*((actual[:,:,None]==actual[:,None,:]).sum(-1)-1))
 def record_text(w,l,t):return f'{w}-{l}'+(f'-{t}' if t else '')
 # Score-coupled proofs do not consume or modify Monte Carlo forecasts.
 from exact_clinching import certify_cached
 clinch_request=dict(season=SEASON,week=week,teams=[dict(id=f['id'],conference=divmap[f['division']],division=f['division'],wins2=int(round(2*today[3][0,i]))) for i,f in enumerate(meta)],scores=actual.tolist(),potential=pot.tolist(),opp=np.asarray(opp,dtype=int).tolist())
 clinch_proof=certify_cached(clinch_request,ROOT/'data/clinching'/str(SEASON))
 details['clinching']={key:clinch_proof[key] for key in ['method','input_hash','complete']}
 details['clinching']['unresolved_checks']=sum(q['status']=='unknown' for q in clinch_proof['queries'])
 rows=[];data={'NFC':[],'AFC':[]}
 for i,f in enumerate(meta):
  g=current[current.franchise_id==f['id']];win=float(today[3][0,i]);ties=int((today[5][0,:,i]==.5).sum())
  # Bonus ties contribute half a win; recover each completed bonus result directly.
  for a,b in [(0,3),(3,6),(6,9),(9,12),(0,12)]:
   if b>week:continue
   sub=actual[a:b];pa=((sub[:,:,None]>sub[:,None,:]).sum(-1)+.5*((sub[:,:,None]==sub[:,None,:]).sum(-1)-1)).sum(0)
   order=np.lexsort((-pot[a:b].sum(0),-sub.sum(0),-pa));ties+=int(i in order[15:17])
  games=week+sum(b<=week for a,b in [(0,3),(3,6),(6,9),(9,12),(0,12)])
  w=int(round(win-ties/2));loss=games-w-ties
  name=f['name']
  playoff=float(q[:,i].mean());division=float(dw[:,i].mean());bye=float((seed[:,i]==1).mean())
  clinch=clinch_proof['teams'][f['id']]['clinch']
  matchups=[]
  for k in range(week,12):
   opponent=meta[opp[k,i]]
   matchups.append(dict(week=k+1,opponent=html.escape(opponent['name'],quote=True),opponentLogo=team_logo(opponent),opponentAbbr=opponent['abbrev'],site='v.' if home[k,i] else '@',projectedScore=float(weekly_projected_scores[k-week,i]),opponentProjectedScore=float(weekly_projected_scores[k-week,opp[k,i]]),probability=float(credits[:,k,i].mean())))
  bonus_games=[dict(label=label,week=b,probability=float(bonus_prob[label][i])) for label,a,b in bonus_specs if b>week]
  projected_wins=float(wins[:,i].mean());calculated=win+sum(x['probability'] for x in matchups)+sum(x['probability'] for x in bonus_games)
  if not np.isclose(projected_wins,calculated,atol=1e-9):raise ValueError('Projected-win components do not add to the forecast')
  weeks=[]
  conference_indices=[j for j,team in enumerate(meta) if divmap[team['division']]==divmap[f['division']]]
  for k in range(week):
   apw=float(actual_ap[k,i]);apl=float(31-apw);ap_ties=int(((actual[k,i]==np.delete(actual[k],i))).sum());ap_wins=int(round(apw-.5*ap_ties));ap_losses=31-ap_wins-ap_ties
   conference_best=max(round(float(actual[k,j]),6) for j in conference_indices)
   weeks.append(dict(week=k+1,points=float(actual[k,i]),potentialPoints=float(pot[k,i]),offensePoints=float(g.loc[g.week==k+1,'off'].iloc[0]),defensePoints=float(g.loc[g.week==k+1,'deff'].iloc[0]),weeklyMoney=round(float(actual[k,i]),6)==conference_best,allPlayRecord=record_text(ap_wins,ap_losses,ap_ties),allPlayPct=apw/31))
  played_matchups=[]
  for k in range(week):
   opponent=meta[opp[k,i]];credit=float(today[5][0,k,i])
   played_matchups.append(dict(week=k+1,opponent=html.escape(opponent['name'],quote=True),opponentLogo=team_logo(opponent),opponentAbbr=opponent['abbrev'],site='v.' if home[k,i] else '@',teamScore=float(actual[k,i]),opponentScore=float(actual[k,opp[k,i]]),result='W' if credit==1 else 'T' if credit==.5 else 'L'))
  played_bonuses=[dict(label=label,week=b,allPlayWins=float(completed_bonus_details[label][0][i]),rank=int(completed_bonus_details[label][1][i]),result='W' if bonus_prob[label][i]==1 else 'T' if bonus_prob[label][i]==.5 else 'L') for label,a,b in bonus_specs if b<=week]
  r=dict(division=str(f['division']),potentialPointsTotal=float(g.potential.sum()),pointsTotal=float(g.points.sum()),franchise_id=f['id'],name=html.escape(name,quote=True),logo=team_logo(f),seed=int(today[2][0,i]),clinch=clinch,projectedQual='y' if projected_dw[0,i] else 'x' if projected_q[0,i] else '',qual='y' if today[1][0,i] else 'x' if today[0][0,i] else '',record=f'{w}-{loss}'+(f'-{ties}' if ties else ''),apPct=float(today[4][0,i]/(31*week)),ppg=f'{g.points.mean():.1f}',pot=float(g.potential.mean()),off=float(g.off.mean()),deff=float(g.deff.mean()),wins=projected_wins,predPct=float(ap[:,i].mean()/372*100),finish=int(projected[0,i]),playoffSeed=str(projected[0,i]) if projected[0,i]<=7 else 'NA',odds=f'{round(playoff*100)}%',div=f'{round(division*100)}%',bye=f'{round(bye*100)}%',playoffProbability=playoff,divisionProbability=division,byeProbability=bye,seedProbabilities=(np.bincount(seed[:,i],minlength=17)[1:17]/len(seed)).tolist(),projectedPoints=float(final_points[i]),projectedPPG=float(mu[i]) if week<12 else None,projectedPotentialPoints=float(final_pot[i]),winDetails=dict(currentWins=win,matchups=matchups,bonusGames=bonus_games),actualDetails=dict(weeks=weeks,matchups=played_matchups,bonusGames=played_bonuses))
  h2h=today[5][0,:,i];hw=int((h2h==1).sum());hl=int((h2h==0).sum());ht=int((h2h==.5).sum())
  others=np.delete(actual,i,axis=1);own=actual[:,i,None]
  aw=int((own>others).sum());al=int((own<others).sum());at=int((own==others).sum())
  assert aw+al+at==31*week and aw+.5*at==today[4][0,i]
  potential_others=np.delete(pot,i,axis=1);potential_own=pot[:,i,None]
  pw=int((potential_own>potential_others).sum());pl=int((potential_own<potential_others).sum());pt=int((potential_own==potential_others).sum())
  assert pw+pl+pt==31*week
  r.update(potentialApRecord=record_text(pw,pl,pt),h2hRecord=record_text(hw,hl,ht),bonusRecord=record_text(w-hw,loss-hl,ties-ht),apRecord=record_text(aw,al,at),remainingSos=float(np.mean(today[4][0,opp[week:,i]]/(31*week))*100) if week<12 else None)
  rows.append(r);data['NFC' if divmap[f['division']]=='00' else 'AFC'].append(r)
 for r in rows:
  r['ranks']={}
  for key in ['off','deff','pot']:
   values=np.round([t[key] for t in rows],6);value=round(r[key],6)
   r['ranks'][key]=dict(rank=int(1+(values>value).sum()),tied=bool((values==value).sum()>1))
 for c in data:data[c].sort(key=lambda t:t['seed'])
 return data,details,swing

def render(data,week,status,n_sims,updated,through_week=None,write_index=True):
 from gm_profiles import gm_profiles
 _,_,_,_,career_current,career_week,_=load_source()
 profiles=gm_profiles(ROOT,SEASON,career_week,career_current)
 from playoff_display import display_payload
 data,draft=display_payload(data,min(week,12),career_current)
 template=(ROOT/'scripts/templates/playoff.html').read_text(encoding='utf8')
 template=template.replace('src="bracket.html"',f'src="bracket-week-{week+1:02}.html?v=series-divider-2"')
 out=ROOT/'docs/playoff-picture';out.mkdir(parents=True,exist_ok=True)
 through_week=week if through_week is None else through_week
 def outlook_label(w):return f'Week {w+1} Outlook'
 options=''.join(f'<option value="week-{w+1:02}.html"'+(' selected' if w==week else '')+f'>{outlook_label(w)}</option>' for w in range(through_week,0,-1))
 dropdown=f'<div class="fafl-outlook-nav"><select aria-label="Weekly outlook" onchange="location.href=this.value">{options}</select></div>'
 replacements={'__GM_PROFILES__':json.dumps(profiles,allow_nan=False).replace('</','<\\/'),'__DATA__':json.dumps(data,allow_nan=False).replace('</','<\\/'),'__DRAFT__':json.dumps(draft,allow_nan=False).replace('</','<\\/'),'__SHIELD__':'https://www43.myfantasyleague.com/fflnetdynamic2019/22686_league_logo.jpg','__SEASON__':str(SEASON),'__HEADING__':outlook_label(week),'__WEEK__':str(week),'__STATUS__':status.lower(),'__SIMS__':f'{n_sims:,}','__TRAINING__':'2021–2025','__UPDATED__':datetime.strptime(updated,'%Y-%m-%d %H:%M UTC').replace(tzinfo=timezone.utc).astimezone(ZoneInfo('America/New_York')).strftime('%Y-%m-%d %I:%M %p %Z') if updated.endswith(' UTC') else updated,'__DROPDOWN__':dropdown,'__FULL_FILE__':f'week-{week+1:02}.csv'}
 for k,v in replacements.items():template=template.replace(k,v)
 page='<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="clinch-method" content="score-coupled-clinch-v1-real"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FAFL Playoff Picture</title><style>:root{color-scheme:light dark}body{margin:0;padding:12px;background:light-dark(#f5f7fa,#151c25)}#fafl-playoff-design{max-width:1100px;margin:auto}a{color:light-dark(#235789,#89bce8)}</style></head><body>'+template+'</body></html>'
 filenames=[f'week-{week+1:02}.html']+(['index.html'] if write_index else [])
 for filename in filenames:(out/filename).write_text(page,encoding='utf8')
 flat=[{k:v for k,v in r.items() if k!='ranks'} for c in data.values() for r in c]
 pd.DataFrame(flat).to_csv(out/f'week-{week+1:02}.csv',index=False)

def render_outlooks(data,completed,status,n_sims,updated):
 # Standings freeze after Week 12. The bracket continues through the postseason.
 for through in range(min(completed,12),completed+1):
  latest=through==completed
  render(data,through,status if latest else 'official',n_sims,updated,
         through_week=completed,write_index=latest)

def save_source(meta,divmap,opp,home,current,week,status):
 current.to_csv(ROOT/'data/current_weekly.csv',index=False)
 payload=dict(meta=meta,divmap=divmap,opp=opp.tolist(),home=home.tolist(),week=week,status=status,
              scraped_at=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))
 (ROOT/'data/weekly_source_context.json').write_text(json.dumps(payload,indent=2),encoding='utf8')

def load_source():
 payload=json.loads((ROOT/'data/weekly_source_context.json').read_text(encoding='utf8'))
 current=pd.read_csv(ROOT/'data/current_weekly.csv',dtype={'franchise_id':str})
 current.franchise_id=current.franchise_id.str.zfill(4)
 return payload['meta'],payload['divmap'],np.asarray(payload['opp'],dtype=int),np.asarray(payload['home'],dtype=bool),current,int(payload['week']),payload['status']

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--week',type=int);parser.add_argument('--status',choices=['official','unofficial','reported'],default=None);parser.add_argument('--simulations',type=int,default=DEFAULT_SIMULATIONS);parser.add_argument('--stage',choices=['all','source','elo-shadow','bonus','playoff'],default='all');args=parser.parse_args()
 week=args.week if args.week is not None else int(os.environ['READY_WEEK']) if os.environ.get('READY_WEEK') else completed_week()
 if not 1<=week<=17:raise ValueError('No completed regular-season week available')
 if args.simulations<100:raise ValueError('At least 100 simulations required')
 if args.stage in ['all','source']:
  args.status=args.status or 'reported'
  meta,divmap,opp,home,current=fetch_current(week);current.franchise_id=current.franchise_id.astype(str).str.zfill(4)
  save_source(meta,divmap,opp,home,current,week,args.status)
 else:
  meta,divmap,opp,home,current,week,cached_status=load_source()
  args.status=args.status or cached_status
 if args.stage=='source':
  print(f'Validated one FAFL MFL snapshot through Week {week}: {len(current)} team-week rows')
  return
 if args.stage in ['all','elo-shadow']:
  names={str(f['id']).zfill(4):f['name'] for f in meta};elo_input=current.copy();elo_input['franchise_name']=elo_input.franchise_id.map(names)
  shadow=calculate_elo(elo_input,SEASON);shadow.to_csv(ROOT/'data/elo_shadow_ratings.csv',index=False)
  if args.stage=='elo-shadow':return
 if args.stage in ['all','bonus']:
  calculate_bonus_games(current,meta).to_csv(ROOT/'data/bonus_games.csv',index=False)
  if args.stage=='bonus':return
 report_week=min(week,12);history=historical();regular=current[current.week<=12]
 if report_week<12:
  from upcoming_sharks import refresh
  refresh(ROOT,SEASON,report_week+1)
 stamp=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
 for prior in range(1,report_week):
  prior_data,_,_=forecast(history,regular[regular.week<=prior],meta,divmap,opp,home,prior,args.simulations)
  render(prior_data,prior,'official',args.simulations,stamp,through_week=week,write_index=False)
 model_started=time.perf_counter()
 data,details,swing=forecast(history,regular,meta,divmap,opp,home,report_week,args.simulations)
 details['forecast_runtime_seconds']=round(time.perf_counter()-model_started,3)
 details['base_forecast_runtime_seconds']=round(details['forecast_runtime_seconds']-details.get('playoff_swing_runtime_seconds',0),3)
 details['playoff_swing_matchups']=len(swing)
 pd.DataFrame(swing).to_csv(ROOT/'data/playoff_swing.csv',index=False)
 if 12 <= week < 17 and os.getenv('REFRESH_PROCESS','preliminary') != 'corrections':
  # Reuse the last identifiable regular-season fit with completed Week 12
  # features. Do not import lineup-based or in-game projections.
  write_postseason_gotw_points(history,regular,week)
 render_outlooks(data,week,args.status,args.simulations,stamp)
 payload=dict(season=SEASON,through_week=week,status=args.status,updated_at=stamp,simulations=args.simulations,model=details,conferences=data)
 (ROOT/'data/current_forecast.json').write_text(json.dumps(payload,indent=2,allow_nan=False),encoding='utf8')
 current.to_csv(ROOT/'data/current_weekly.csv',index=False)
 print(f'Built FAFL report through Week {week}: 32 teams, {args.simulations} simulations, {stamp}')

if __name__=='__main__':main()

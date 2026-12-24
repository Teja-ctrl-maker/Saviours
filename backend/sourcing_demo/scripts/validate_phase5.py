"""Read-only validation of the Phase 5 replay, network and forward cases."""

from datetime import date, timedelta
from collections import defaultdict

CHECKS = {
    "foreign keys": "pragma main.foreign_key_check",
    "canonical events": """select event_id,source_id,event_type,started,duration_days,loss_pct from p2.disruptions except
 select legacy_id,source,kind,onset,duration_days,loss_pct from main.events where origin='P2_EVENT'""",
    "event provenance": """select event from main.events where (origin='STRESS')!=(scenario!='REPLAY') or
 (origin='P2_REPORT' and (onset is not null or actual_end is not null or duration_days is not null)) or
 (origin='STRESS' and (actual_end is not null or estimated_end is not date(onset,'+'||duration_days||' days'))) or
 (origin='P2_EVENT' and actual_end is not date(onset,'+'||duration_days||' days'))""",
    "historical coverage": """select order_id,cause,coalesce('E'||event_id,'REPORT-'||order_id) from p2.orders where cause!='NORMAL'
 except select po,kind,event from link_review where scenario='REPLAY'""",
    "signal dates": "select order_id,sent from p2.messages where kind='DELAY' except select po,notice_day from links",
    "network membership": """select event,l.site from main.locations l join main.events e using(event)
 left join p2.connections c on c.site=l.site and c.node=e.source where e.scope='NETWORK' and (c.node is null or e.source is not l.node)""",
    "geography": """select l.event,l.site from main.locations l join main.events e using(event)
 left join p2.facilities f on f.site=l.site join p2.industrial_zones z using(zone_id) join p2.cities c using(city_id)
 join p2.regions r using(region_id) where l.sid is not f.supplier_id or l.city is not c.city_id or l.zone is not f.zone_id or
 l.latitude is not c.latitude or l.longitude is not c.longitude or l.country is not r.country_code or l.timezone is not c.timezone or
 f.opened_year>cast(substr(coalesce(e.onset,e.detected),1,4) as integer) or (e.scope='ZONE' and l.zone!=e.source) or (e.scope='SITE' and l.site!=e.source)""",
    "order report scope": "select event from main.events e join links using(event) where scope='ORDER' and source!=po",
    "route provenance": """select event,r.site from main.routes r left join p2.routes x on x.site=r.site and x.plant_id=r.plant
 where r.km is not x.estimated_km or r.normal_days is not x.transit_days or r.mode is not x.mode""",
    "dependency coverage": """select event,upstream_id,direct_id,input_category,share_pct,buffer_days,switching_days,switch_cost_paise
 from main.events join p2.dependencies on source=upstream_id where kind='INPUT_SHORTAGE' except
 select event,upstream,direct,input_category,share_pct,buffer_days,switch_days,switch_paise from propagation""",
    "buffer propagation": """select event,direct from propagation join main.events using(event)
 where upstream!=source or depth!=1 or exposed_days!=max(0,duration_days-buffer_days)
 or capacity_loss_pct!=case when exposed_days=0 then 0 else share_pct end
 or impact_start is not case when exposed_days>0 then date(onset,'+'||buffer_days||' days') end""",
    "propagated facilities": """select f.event,f.site from main.facilities f join main.locations l using(event,site) join main.events e using(event)
 left join propagation g on g.event=e.event and g.direct=l.sid where e.scope='UPSTREAM' and
 (g.upstream is null or f.loss_pct!=g.capacity_loss_pct or f.exposed_days!=g.exposed_days)""",
    "capacity basis": """select f.event,f.site from main.facilities f join p2.resources r using(resource)
 where f.site!=r.site or f.daily_minutes!=r.daily_minutes or f.lost_minutes!=f.daily_minutes*f.loss_pct*f.exposed_days/100
 or f.loss_pct not between 0 and 100""",
    "historical capacity": """select resource,month,'E'||event_id,normal_min,outage_min,maintenance_min,other_commitments_min,reserve_min,free_min,used_min
 from p2.resource_month where event_id is not null except select resource,month,event,normal_min,outage_min,maintenance_min,other_commitments_min,reserve_min,free_min,used_min from monthly_capacity""",
    "historical lost minutes": "select m.event from monthly_capacity m join main.facilities f using(event,site) where f.resource!=m.resource or m.outage_min!=f.lost_minutes",
    "order exposure": """select event,po from links l join purchase_orders p using(po) where p.site!=l.site or p.plant!=l.plant or exposed_qty>qty
 or (basis='MONTHLY_ONLY' and overlap_days!=0) or (basis='MONTHLY_LINK' and overlap_days<=0)""",
    "source orders": """select po,sid,site,plant,mat,source,ordered,due,qty,paise from p3.purchases except
 select po,sid,site,plant,mat,source,ordered,due,qty,paise from purchase_orders""",
    "purchase capabilities": """select po from purchase_orders p join p2.eligibility e on p.cap=e.capability
 where sid!=supplier_id or p.site!=e.site or mat!=material_id or plant!=plant_id or p.resource!=e.resource""",
    "source commitments": "select order_id,revision,recorded,promised,quantity from p2.commitments except select * from promises",
    "historical shipments": "select order_id,batch,dispatch,arrival,qty,rejected from p2.shipments except select po,batch,dispatch,arrival,qty,rejected from batches",
    "lot releases": "select po,batch,arrival,release,qty,rejected from p3.lots except select po,batch,arrival,release,qty,rejected from batches",
    "purchase balances": """select po from purchase_orders left join (select po,sum(qty) n,sum(rejected) bad,max(arrival) last,max(release) released from batches group by po) using(po)
 where received!=coalesce(n,0) or rejected!=coalesce(bad,0) or completed is not case when outstanding=0 then last end or
 last_release is not case when outstanding=0 and released<='2027-06-30' then released end""",
    "contract reconciliation": """select ref,doc,cap,deadline,state,completed,remaining,assessed from p4.orders join p4.results using(ref) where cap is not null
 except select po,doc,cap,contract_due,contract_state,completed,outstanding,delay_paise from purchase_orders""",
    "approved changes": "select ref,kind,new_value,known,effective,status from p4.amendments join purchase_orders on po=ref except select * from changes",
    "timing": """select i.po from impacts i join purchase_orders p using(po) left join changes c using(po) where as_of<ordered
 or as_of>'2027-06-30' or legal_due is not case when status='APPROVED' and kind='EXTENSION' and max(known,effective)<=as_of then new_due else due end
 or forecast_delay_days!=max(0,julianday(projected_eta)-julianday(legal_due)) or projected_release!=date(projected_eta,'+1 day')""",
    "promise visibility": """select i.po from impacts i left join promises p on i.po=p.po and p.recorded<=as_of and p.promised=i.latest_promise
 where scenario='REPLAY' and (p.po is null or i.projected_eta!=p.promised or
 exists(select 1 from promises z where z.po=i.po and z.recorded<=as_of and z.revision>p.revision))""",
    "no duplicate exposure": """select po from purchase_orders p left join impacts i using(po) group by po having count(i.po)!=1 or affected+unaffected!=qty
 or at_risk_paise!=affected*paise or (source='PHASE2')!=(scenario='REPLAY')""",
    "scenario isolation": """select po from impacts i join cases c using(scenario) join purchase_orders using(po) where mode='ISOLATED_STRESS'
 and (as_of!=ordered or as_of!=decision_day or i.latest_promise is not null or baseline_eta!=due or projected_eta<due)""",
    "stress membership": """select l.po from links l join main.events e using(event) join impacts i using(po) where i.scenario!=e.scenario
 or i.affected=0 or (e.origin='STRESS' and e.detected!=i.as_of)""",
    "freight timing": """select po from links l join main.events e using(event) join main.routes r using(event,site,plant) join purchase_orders p using(po)
 where e.kind='FREIGHT_BLOCK' and (date(p.due,'-'||normal_days||' days')!=onset or r.extra_days!=e.duration_days)""",
    "overlap timing": """select l.po from links l join purchase_orders p using(po) join main.events e using(event)
 left join propagation g on e.event=g.event and g.direct=p.sid
 where origin='P2_EVENT' and overlap_days!=max(0,julianday(min(e.actual_end,date(p.due,'+1 day')))-julianday(max(p.ordered,coalesce(g.impact_start,e.onset))))""",
    "release balance": "select po from order_status where qty!=quality_hold+released_good+released_rejects+outstanding",
    "complete trace": "select event from main.events e where not exists(select 1 from main.locations l where l.event=e.event)",
    "contract relief trace": """select ref from p4.relief r left join links l on l.po=ref and l.event='E'||r.event_id
    where l.po is null or l.site!=r.site or (admitted>0 and (l.overlap_days<admitted or l.basis='MONTHLY_ONLY'))""",
    "hazard vulnerability": """select f.event,f.site from main.facilities f join main.events e using(event)
    join main.locations l using(event,site) left join p2.exposure x on x.site=f.site and x.hazard=case e.kind when 'FLOOD' then 'flood' when 'GRID_OUTAGE' then 'outage' else 'heat' end
    where e.kind in ('GRID_OUTAGE','FLOOD','HEAT') and x.modeled_loss_pct is not f.loss_pct""",
    "no false history": "select po from purchase_orders p join impacts using(po) where outstanding>0 and (completed is not null or delay_paise is not null)",
}


def validate(db):
    if db.execute("pragma main.integrity_check").fetchone()[0] != "ok":
        raise ValueError("integrity")
    for name, sql in CHECKS.items():
        row = db.execute(sql).fetchone()
        if row:
            raise ValueError((name, tuple(row)))
    counts = {
        t: db.execute("select count(*) from main." + t).fetchone()[0]
        for t in (
            "cases",
            "events",
            "locations",
            "facilities",
            "routes",
            "propagation",
            "monthly_capacity",
            "stress_capacity",
            "purchase_orders",
            "links",
            "promises",
            "batches",
            "changes",
            "impacts",
        )
    }
    for name, n in {
        "purchase_orders": 59915,
        "impacts": 59915,
        "monthly_capacity": 2677,
        "cases": 27,
        "promises": 67994,
    }.items():
        if counts[name] != n:
            raise ValueError(name)
    validate_stress(db)
    return counts


def validate_stress(db):
    # Independent reconstruction from facility exposures, operating calendars and routing.
    maxima = defaultdict(int)
    route = defaultdict(int)
    calendars = {}
    for (
        case,
        resource,
        start,
        daily,
        workdays,
        days,
        loss,
        offset,
        kind,
    ) in db.execute("""select e.scenario,f.resource,e.detected,f.daily_minutes,s.days_per_week,
 f.exposed_days,f.loss_pct,coalesce(g.buffer_days,0),kind from main.facilities f join main.locations l using(event,site)
 join main.events e using(event) join p2.schedules s using(site) left join propagation g on g.event=e.event and g.direct=l.sid
 where e.origin='STRESS' and (f.loss_pct>0 or kind='FREIGHT_BLOCK')"""):
        calendars[case, resource] = (date.fromisoformat(start), daily, workdays)
        if kind == "FREIGHT_BLOCK":
            route[case, resource] = max(route[case, resource], days)
        for n in range(offset, offset + days):
            maxima[case, resource, n] = max(maxima[case, resource, n], loss)
    expected = {}
    delays = {}
    for (case, resource), (start, daily, workdays) in calendars.items():
        lost = 0
        for n in range(7):
            d = start + timedelta(days=n)
            normal = daily if d.weekday() < workdays else 0
            minutes = normal * maxima[case, resource, n] // 100
            expected[case, resource, str(d)] = (normal, minutes)
            lost += minutes
        delays[case, resource] = (lost + daily - 1) // daily + route[case, resource]
    for case, resource, d, normal, loss in db.execute(
        "select scenario,resource,day,normal_min,loss_min from stress_capacity"
    ):
        if expected.pop((case, resource, d), None) != (normal, loss):
            raise ValueError(("daily capacity", case, resource, d))
    if expected:
        raise ValueError("missing capacity days")
    for case, ref, resource, delay, affected, qty in db.execute(
        "select scenario,po,resource,forecast_delay_days,affected,qty from impacts join purchase_orders using(po) where source='FORWARD'"
    ):
        if delays.get((case, resource), 0) != delay or affected != (
            qty if delay else 0
        ):
            raise ValueError(("stress delay", ref))

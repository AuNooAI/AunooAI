"""Live-cycle failures: provider dead pages must not become measured success."""
import json
import pytest
from app.services import market_collect as mc, entity_ingest, entity_scheduler


class Point:
    def commit(self):
        pass
    def rollback(self):
        pass


class Connection:
    def __init__(self,source='crunchbase_company'):
        self.row={'source':source,'requested_brand_ids':[1,2], 'metrics':{}}
        self.writes=[]
    def execute(self,sql,params=None):
        self.writes.append((str(sql),params))
        if params and 'coverage' in params:
            self.row['metrics'].update(json.loads(params['coverage']))
        return self
    def mappings(self):
        return self
    def first(self):
        return self.row
    def begin_nested(self):
        return Point()


@pytest.mark.parametrize('source',['linkedin_company_post','linkedin_company_profile','crunchbase_company'])
def test_error_record_is_counted_for_every_scheduled_content_source(monkeypatch,source):
    error={'error_code':'dead_page','error':'page unavailable',
           'input':{'url':'https://www.linkedin.com/company/missing'}}
    if source=='linkedin_company_post':
        result=mc.ingest_posts(Connection(),run={'id':10,'market_id':2},records=[error],
                               url_to_brand={},brand_names={})
    elif source=='linkedin_company_profile':
        result=mc.ingest_profiles(Connection(),run={'id':10,'market_id':2},records=[error],url_to_brand={})
    else:
        result=mc.ingest_crunchbase(Connection(),run={'id':10,'market_id':2},records=[error],url_to_brand={})
    assert result.get('provider_errors')==1
    assert mc.outcome_status(1,result['stored'],result.get('provider_errors',0))=='failed'


def test_failed_profile_never_writes_an_empty_measurement(monkeypatch):
    snapshots=[]
    monkeypatch.setattr(mc,'store_snapshot',lambda *a,**k:snapshots.append(k) or True)
    monkeypatch.setattr(mc,'_backfill_baseline_from_profile',lambda *a,**k:None)
    mc.ingest_profiles(Connection(),run={'id':10,'market_id':2},
        records=[{'error_code':'dead_page','input':{'url':'https://www.linkedin.com/company/missing'}}],
        url_to_brand={'https://www.linkedin.com/company/missing':2})
    assert snapshots==[]


def test_partial_delivery_preserves_success_and_backs_off_only_failed_vendor(monkeypatch):
    conn=Connection()
    monkeypatch.setattr(mc,'_ingest_for_source',lambda *a,**k:{'stored':1},raising=False)
    monkeypatch.setattr(mc,'crunchbase_url_map',lambda *a:{'https://www.crunchbase.com/organization/missing':2})
    success=[]
    failed=[]
    monkeypatch.setattr(entity_scheduler,'record_success',lambda c,s,ids:success.extend(ids))
    monkeypatch.setattr(entity_scheduler,'record_failure',lambda c,s,ids,**k:failed.extend(ids))
    result=mc.ingest_for_source(conn,run={'id':10,'market_id':2,'source':'crunchbase_company'},
        records=[{'name':'Acme'}, {'error_code':'dead_page',
                 'input':{'url':'https://www.crunchbase.com/organization/missing'}}])
    status=mc.outcome_status(2,result['stored'],result.get('provider_errors',0))
    assert status=='partial'
    entity_ingest._advance_requested_policies(conn,10,status)
    assert success==[1]
    assert failed==[2]


def test_unknown_error_is_visible_without_guessing_a_vendor(monkeypatch):
    conn=Connection()
    monkeypatch.setattr(mc,'_ingest_for_source',lambda *a,**k:{'stored':0},raising=False)
    monkeypatch.setattr(mc,'crunchbase_url_map',lambda *a:{})
    result=mc.ingest_for_source(conn,run={'id':10,'market_id':2,'source':'crunchbase_company'},
        records=[{'error_code':'dead_page','name':'Acme'}])
    assert result['provider_errors']==1
    assert conn.row['metrics']['provider_error_brand_ids']==[]
    assert conn.row['metrics']['unattributed_provider_errors']==1


def test_zero_record_success_still_advances_all_requested_vendors(monkeypatch):
    conn=Connection()
    success=[]
    monkeypatch.setattr(entity_scheduler,'record_success',lambda c,s,ids:success.extend(ids))
    monkeypatch.setattr(entity_scheduler,'record_failure',lambda *a,**k:pytest.fail('empty success is not an error'))
    entity_ingest._advance_requested_policies(conn,10,'succeeded')
    assert success==[1,2]


def test_ats_close_does_not_erase_a_failed_boards_backoff(monkeypatch):
    conn=Connection(source='ats_jobs')
    conn.row['metrics']={'uncovered_brand_ids':[2]}
    success=[]
    failed=[]
    monkeypatch.setattr(entity_scheduler,'record_success',lambda c,s,ids:success.extend(ids))
    monkeypatch.setattr(entity_scheduler,'record_failure',lambda c,s,ids,**k:failed.extend(ids))
    entity_ingest._advance_requested_policies(conn,10,'succeeded')
    assert success==[1] and failed==[2]


def test_job_cap_is_not_mistaken_for_a_provider_error(monkeypatch):
    conn=Connection(source='linkedin_jobs')
    conn.row['metrics']={'uncovered_brand_ids':[2]}
    success=[]
    monkeypatch.setattr(entity_scheduler,'record_success',lambda c,s,ids:success.extend(ids))
    monkeypatch.setattr(entity_scheduler,'record_failure',lambda *a,**k:pytest.fail('a result cap is not a dead page'))
    entity_ingest._advance_requested_policies(conn,10,'succeeded')
    assert success==[1,2]


def test_partial_provider_delivery_does_not_trigger_another_paid_sweep():
    from app.database import get_database_instance
    from app.tasks import market_monitor
    from sqlalchemy import text
    conn=get_database_instance()._temp_get_connection()
    try:
        # Uncommitted fixture: invisible to the service and rolled back below.
        row=conn.execute(text("""INSERT INTO bw_collection_runs
             (market_id,source,provider,status,metrics)
             VALUES (2,'linkedin_company_post','brightdata','partial',
                     '{"provider_error_brand_ids":[2]}'::jsonb)
             RETURNING started_at""")).fetchone()
        assert market_monitor._last_success(conn,2,'linkedin_company_post')==row[0]
    finally:
        conn.rollback()
        conn.close()


def test_partial_close_records_the_reason_and_excludes_unbillable_errors(monkeypatch):
    conn=Connection()
    monkeypatch.setattr(entity_ingest,'on_run_closed',lambda *a:None)
    mc.close_run(conn,10,status='partial',received=5,new=4,provider_errors=1)
    params=conn.writes[0][1]
    assert params['billable']==4
    assert '1 error' in params['err']

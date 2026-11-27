"""Per-camera access decisions. Recognition and access permissions remain independent."""
import asyncio
import hashlib
import logging
import uuid
from datetime import datetime,timedelta
from sqlalchemy import select,text
from db_models import (CameraAccessPolicy as Policy,CameraAccessGrant as Grant,
    CameraAccessPassage as Passage,Identity,IdentityType,IdentityStatus,LiveAlertAuditLog)
log=logging.getLogger(__name__)


def audit(db,action,details,user=None,alert_id=None):
    db.add(LiveAlertAuditLog(user_id=getattr(user,'id',None),username=getattr(user,'username',None),
        alert_id=alert_id,action='camera_access_'+action,details=details,result='success'))


async def lock_camera(db,pipeline):
    await db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),{'key':'camera-access:'+pipeline})


def active(policy,now):
    return bool(policy and policy.enabled and policy.alerts_enabled and
                (policy.paused_until is None or now>=policy.paused_until))


async def ingest_policy(pipeline):
    from db_connection import db_manager
    async with db_manager.get_session() as db:
        p=await db.get(Policy,pipeline)
        return {'enabled':True,'unverifiable':p.alert_unverifiable} if active(p,datetime.utcnow()) else None


def passage_key(pred,source_event,index):
    # VMS supplies a session-scoped track key. A naked numeric track ID is NOT
    # globally unique and must never suppress alerts across camera restarts.
    value=pred.get('access_passage_id')
    if not isinstance(value,str) or not value or len(value)>1024:
        value=f'event:{source_event}:{index}'
    return hashlib.sha256(value.encode()).hexdigest()


async def is_allowed(db,pipeline,identity_id):
    if not identity_id:return False
    return bool(await db.scalar(select(Grant.identity_id).join(Identity,Identity.id==Grant.identity_id).where(
        Grant.pipeline_id==pipeline,Grant.identity_id==identity_id,Identity.type==IdentityType.KNOWN,
        Identity.status.in_([IdentityStatus.ACTIVE,IdentityStatus.PROMOTED]),Identity.merged_into_id.is_(None))))


async def record_observations(db,pipeline,detection_id,captured_at,observations):
    if not observations:return
    now=datetime.utcnow()
    await lock_camera(db,pipeline)
    p=await db.get(Policy,pipeline,populate_existing=True)
    if not active(p,now):return
    # Neither queued captures from before enabling/resuming nor future-dated
    # events may produce a retroactive access alert.
    if captured_at<p.effective_from or captured_at>now+timedelta(seconds=5):return
    for obs in observations:
        if obs['reason']=='unknown' and not p.alert_unknown:continue
        if obs['reason']=='unverifiable' and not p.alert_unverifiable:continue
        row=await db.scalar(select(Passage).where(Passage.pipeline_id==pipeline,Passage.passage_key==obs['key']).with_for_update())
        if row and captured_at<=row.last_seen_at:continue
        identity_id=uuid.UUID(str(obs['identity_id'])) if obs.get('identity_id') else None
        person=await db.get(Identity,identity_id) if identity_id else None
        known=bool(obs['reason']=='known' and person and person.type==IdentityType.KNOWN
            and person.status in (IdentityStatus.ACTIVE,IdentityStatus.PROMOTED) and not person.merged_into_id)
        allowed=known and await is_allowed(db,pipeline,identity_id)
        reason='allowed' if allowed else 'not_whitelisted' if known else ('unverifiable' if obs['reason']=='unverifiable' else 'unknown')
        if reason=='unknown' and not p.alert_unknown:continue
        if row is None:
            row=Passage(id=uuid.uuid4(),pipeline_id=pipeline,passage_key=obs['key'],first_seen_at=captured_at,
                last_seen_at=captured_at,due_at=now+timedelta(seconds=p.verification_seconds),reason=reason,
                status='pending',policy_version=p.version,version=0,notified_version=0)
            db.add(row)
        # Weak later evidence never erases a previously accepted known match.
        if not known and row.reason in ('allowed','not_whitelisted'):
            row.last_seen_at=captured_at
            continue
        old_status=row.status
        if row.policy_version!=p.version:
            row.policy_version=p.version
            row.due_at=now+timedelta(seconds=p.verification_seconds)
        row.last_seen_at=captured_at;row.identity_id=identity_id;row.identity_name=person.display_name if known else None
        row.reason=reason;row.detection_id=detection_id;row.similarity=obs.get('similarity') if known else None
        row.snapshot_path=obs.get('snapshot_path') or row.snapshot_path;row.version+=1
        if row.resolved_by is not None:
            # An operator's completed review remains closed for this passage.
            continue
        if allowed:
            if row.alerted_at:
                row.status='resolved';row.resolved_at=now;row.resolution_note='Authorized person recognized in a later observation of the same passage.'
            else:row.status='allowed'
        elif row.status not in ('dismissed','acknowledged'):
            row.status='new' if known or row.alerted_at else 'pending'
            if row.status=='new':row.alerted_at=row.alerted_at or now
        if row.status!=old_status:
            audit(db,'decision',{'before':old_status,'after':row.status,'reason':reason,'detection_id':detection_id,'policy_version':p.version},alert_id=row.id)
    await db.flush()


async def tick():
    """Durable verification deadlines and notification retries, safe across API workers."""
    from db_connection import db_manager
    from backend.core.websocket_manager import ws_manager
    now=datetime.utcnow()
    async with db_manager.get_session() as db:
        # Shared scheduler lock prevents double state transitions. Never wait
        # holding row locks while another worker broadcasts.
        if not await db.scalar(text('SELECT pg_try_advisory_xact_lock(734921,17)')):return
        pending=(await db.scalars(select(Passage).where(Passage.status=='pending',Passage.due_at<=now).limit(100))).all()
        for row in pending:
            await lock_camera(db,row.pipeline_id)
            row=await db.get(Passage,row.id,with_for_update=True,populate_existing=True)
            if row.status!='pending':continue
            p=await db.get(Policy,row.pipeline_id,populate_existing=True)
            if not active(p,now) or p.version!=row.policy_version:
                row.status='paused'
            elif await is_allowed(db,row.pipeline_id,row.identity_id):
                row.status='allowed';row.reason='allowed'
            else:
                row.status='new';row.alerted_at=now
            row.version+=1
            audit(db,'decision',{'after':row.status,'reason':row.reason},alert_id=row.id)
        await db.flush()
        notifications=[(r.id,r.pipeline_id,r.version) for r in (await db.scalars(select(Passage).where(
            Passage.alerted_at.is_not(None),Passage.notified_version<Passage.version).limit(100))).all()]
    # All evidence and alert state above is committed before notifications.
    for ident,pipeline,version in notifications:
        try:
            await ws_manager.broadcast({'type':'camera_access_alert','id':str(ident),'version':version},pipeline_id=pipeline,admin_only=True)
            async with db_manager.get_session() as db:
                row=await db.get(Passage,ident,with_for_update=True)
                if row:row.notified_version=max(row.notified_version,version)
        except Exception:
            log.warning('Access alert notification will retry id=%s',ident)


async def run():
    while True:
        try:await tick()
        except asyncio.CancelledError:raise
        except Exception:log.exception('Camera access alert dispatch failed; retrying')
        await asyncio.sleep(1)

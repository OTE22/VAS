"""Administrator-managed camera whitelist and independent access-alert review."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query
from fastapi.responses import FileResponse
from pydantic import BaseModel,Field
from sqlalchemy import select,func,delete
from db_connection import get_db
from db_models import (CameraAccessPolicy as Policy,CameraAccessGrant as Grant,CameraAccessPassage as Passage,
    Pipeline,Identity,IdentityImage,IdentityType,IdentityStatus,User,LiveAlertAuditLog)
from backend.auth.auth_service import require_role
from backend.routes.upload import require_upload_csrf
from backend.core.camera_access import lock_camera,active,audit
from backend.utils.time_utils import iso_utc
from backend.utils.path_utils import path_to_url
from config import settings
admin=require_role(['admin'])
router=APIRouter(tags=['Camera Access'],dependencies=[Depends(admin)])

@router.get('/admin/camera-access',include_in_schema=False)
async def page():return FileResponse('frontend/admin/camera-access.html')


def policy_json(p,pipeline):
    return {'pipeline_id':pipeline.pipeline_id,'name':pipeline.location_name or pipeline.pipeline_id,
        'enabled':p.enabled if p else False,'alerts_enabled':p.alerts_enabled if p else True,
        'paused_until':iso_utc(p.paused_until) if p and p.paused_until else None,
        'alert_unknown':p.alert_unknown if p else True,'alert_unverifiable':p.alert_unverifiable if p else False,
        'verification_seconds':p.verification_seconds if p else 2,'version':p.version if p else 0,
        'status':'active' if active(p,datetime.utcnow()) else 'paused' if p and p.enabled else 'monitoring_only'}


@router.get('/api/camera-access/cameras')
async def cameras(db=Depends(get_db)):
    rows=(await db.execute(select(Pipeline,Policy).outerjoin(Policy,Policy.pipeline_id==Pipeline.pipeline_id).order_by(Pipeline.location_name,Pipeline.pipeline_id))).all()
    counts=dict((await db.execute(select(Grant.pipeline_id,func.count()).group_by(Grant.pipeline_id))).all())
    return {'items':[policy_json(p,c)|{'allowed_count':counts.get(c.pipeline_id,0)} for c,p in rows]}


async def details(db,pipeline):
    camera=await db.scalar(select(Pipeline).where(Pipeline.pipeline_id==pipeline))
    if not camera:raise HTTPException(404,'Camera not found.')
    p=await db.get(Policy,pipeline,populate_existing=True)
    people=(await db.scalars(select(Identity).join(Grant,Grant.identity_id==Identity.id).where(Grant.pipeline_id==pipeline).order_by(Identity.display_name))).all()
    return policy_json(p,camera)|{'people':[{'id':str(i.id),'name':i.display_name or 'Unnamed person',
        'active':i.type==IdentityType.KNOWN and i.status in (IdentityStatus.ACTIVE,IdentityStatus.PROMOTED) and not i.merged_into_id,
        'photo_url':path_to_url(i.best_snapshot_path,settings.STORAGE_DIR) if i.best_snapshot_path else None} for i in people]}


@router.get('/api/camera-access/cameras/{pipeline}')
async def camera(pipeline:str,db=Depends(get_db)):return await details(db,pipeline)


class PolicyWrite(BaseModel):
    version:int=Field(ge=0)
    enabled:bool
    alerts_enabled:bool=True
    paused_until:datetime|None=None
    alert_unknown:bool=True
    alert_unverifiable:bool=False
    verification_seconds:int=Field(2,ge=0,le=30)
    identity_ids:list[UUID]=Field(default_factory=list,max_length=5000)
    confirm_empty:bool=False


async def save_policy(db,pipeline,body,user):
    await lock_camera(db,pipeline)
    camera=await db.scalar(select(Pipeline).where(Pipeline.pipeline_id==pipeline))
    if not camera:raise HTTPException(404,'Camera not found.')
    p=await db.get(Policy,pipeline,populate_existing=True)
    if body.version!=(p.version if p else 0):raise HTTPException(409,'Camera access rules changed. Reload before saving.')
    ids=set(body.identity_ids)
    if ids:
        valid=set((await db.scalars(select(Identity.id).where(Identity.id.in_(ids),Identity.type==IdentityType.KNOWN,
            Identity.status.in_([IdentityStatus.ACTIVE,IdentityStatus.PROMOTED]),Identity.merged_into_id.is_(None)))).all())
        if ids!=valid:raise HTTPException(422,'Whitelist must contain only current, active Known People. Remove inactive or merged entries.')
    if body.enabled and not ids and not body.confirm_empty:
        raise HTTPException(422,'An empty whitelist allows nobody. Confirm explicitly before enabling it.')
    pause=body.paused_until
    if pause:
        if pause.tzinfo is None:raise HTTPException(422,'Pause time must include a timezone.')
        pause=pause.astimezone(timezone.utc).replace(tzinfo=None)
        if pause<=datetime.utcnow():raise HTTPException(422,'Choose a future pause time.')
    old=await details(db,pipeline)
    if not p:
        p=Policy(pipeline_id=pipeline,version=0);db.add(p)
    now=datetime.utcnow()
    for key in ('enabled','alerts_enabled','alert_unknown','alert_unverifiable','verification_seconds'):setattr(p,key,getattr(body,key))
    p.paused_until=pause;p.version+=1;p.updated_at=now;p.updated_by=user.id
    # Timed pause cannot replay captures observed while paused after its expiry.
    p.effective_from=max(now,pause) if pause else now
    await db.flush()
    await db.execute(delete(Grant).where(Grant.pipeline_id==pipeline))
    db.add_all([Grant(pipeline_id=pipeline,identity_id=i,created_by=user.id,created_at=now) for i in ids])
    audit(db,'policy_saved',{'pipeline_id':pipeline,'before':old,'after':body.model_dump(mode='json'),'version':p.version},user)
    await db.flush()
    return await details(db,pipeline)


@router.put('/api/camera-access/cameras/{pipeline}',dependencies=[Depends(require_upload_csrf)])
async def update_camera(pipeline:str,body:PolicyWrite,db=Depends(get_db),user:User=Depends(admin)):
    result=await save_policy(db,pipeline,body,user);await db.commit();return result


@router.get('/api/camera-access/people/{identity}')
async def person_cameras(identity:UUID,db=Depends(get_db)):
    person=await db.get(Identity,identity)
    if not person:raise HTTPException(404,'Person not found.')
    grants=set((await db.scalars(select(Grant.pipeline_id).where(Grant.identity_id==identity))).all())
    result=await cameras(db)
    return {'person':{'id':str(person.id),'name':person.display_name,'known':person.type==IdentityType.KNOWN and person.status in (IdentityStatus.ACTIVE,IdentityStatus.PROMOTED) and not person.merged_into_id},
        'items':[row|{'allowed':row['pipeline_id'] in grants} for row in result['items']]}


class GrantWrite(BaseModel):
    version:int=Field(ge=0)
    allowed:bool
    confirm_empty:bool=False


@router.put('/api/camera-access/people/{identity}/cameras/{pipeline}',dependencies=[Depends(require_upload_csrf)])
async def grant_person(identity:UUID,pipeline:str,body:GrantWrite,db=Depends(get_db),user:User=Depends(admin)):
    current=await details(db,pipeline)
    ids={UUID(i['id']) for i in current['people']}
    if body.allowed:ids.add(identity)
    else:ids.discard(identity)
    policy=PolicyWrite(**{k:current[k] for k in ('enabled','alerts_enabled','paused_until','alert_unknown','alert_unverifiable','verification_seconds')},
        version=body.version,identity_ids=list(ids),confirm_empty=body.confirm_empty)
    result=await save_policy(db,pipeline,policy,user);await db.commit();return result


def alert_json(row,camera_name):
    return {'id':str(row.id),'pipeline_id':row.pipeline_id,'camera':camera_name or row.pipeline_id,
        'identity_id':str(row.identity_id) if row.identity_id else None,'identity_name':row.identity_name,
        'detection_id':row.detection_id,'reason':row.reason,'status':row.status,'similarity':row.similarity,
        'first_seen_at':iso_utc(row.first_seen_at),'last_seen_at':iso_utc(row.last_seen_at),
        'alerted_at':iso_utc(row.alerted_at) if row.alerted_at else None,
        'acknowledged_at':iso_utc(row.acknowledged_at) if row.acknowledged_at else None,
        'resolved_at':iso_utc(row.resolved_at) if row.resolved_at else None,'resolution_note':row.resolution_note,
        'version':row.version,'snapshot_url':f'/api/camera-access/alerts/{row.id}/snapshot' if row.snapshot_path else None}


@router.get('/api/camera-access/alerts')
async def alerts(status:Literal['all','new','acknowledged','resolved','dismissed']='all',identity_id:UUID|None=None,
                 pipeline_id:str|None=None,limit:int=Query(50,ge=1,le=200),offset:int=Query(0,ge=0),db=Depends(get_db)):
    filters=[Passage.alerted_at.is_not(None)]
    if status!='all':filters.append(Passage.status==status)
    if identity_id:filters.append(Passage.identity_id==identity_id)
    if pipeline_id:filters.append(Passage.pipeline_id==pipeline_id)
    total=await db.scalar(select(func.count()).select_from(Passage).where(*filters))
    rows=(await db.execute(select(Passage,Pipeline.location_name).outerjoin(Pipeline,Pipeline.pipeline_id==Passage.pipeline_id)
        .where(*filters).order_by(Passage.alerted_at.desc(),Passage.id).limit(limit).offset(offset))).all()
    return {'items':[alert_json(r,n) for r,n in rows],'total':total}


@router.get('/api/camera-access/live-alerts')
async def live_alerts(since: datetime | None = None, db=Depends(get_db)):
    """Register a visible page, or read recent unacknowledged alerts since registration."""
    now = datetime.utcnow()
    if since is None:
        return {'since': iso_utc(now), 'ids': []}
    if since.tzinfo is None:
        raise HTTPException(422, 'Use the UTC timestamp returned by live-alerts.')
    # Overlap reads so a notification arriving just before its transaction is
    # visible can still be picked up by the next poll. IDs deduplicate delivery.
    cutoff = max(since.astimezone(timezone.utc).replace(tzinfo=None), now - timedelta(seconds=30))
    ids = await db.scalars(
        select(Passage.id).where(Passage.status == 'new', Passage.alerted_at > cutoff,
                                 Passage.alerted_at <= now)
        .order_by(Passage.alerted_at.desc(), Passage.id).limit(200)
    )
    return {'since': iso_utc(since), 'ids': [str(identity) for identity in ids]}


@router.get('/api/camera-access/alerts/{identity}')
async def alert(identity:UUID,db=Depends(get_db)):
    row=(await db.execute(select(Passage,Pipeline.location_name).outerjoin(Pipeline,Pipeline.pipeline_id==Passage.pipeline_id).where(Passage.id==identity,Passage.alerted_at.is_not(None)))).first()
    if not row:raise HTTPException(404,'Alert not found.')
    history=(await db.scalars(select(LiveAlertAuditLog).where(LiveAlertAuditLog.alert_id==identity,LiveAlertAuditLog.action.like('camera_access_%')).order_by(LiveAlertAuditLog.created_at))).all()
    reference = await db.scalar(select(IdentityImage.storage_path).where(IdentityImage.identity_id==row[0].identity_id,IdentityImage.is_primary.is_(True))) if row[0].identity_id else None
    return alert_json(*row)|{'reference_url':path_to_url(reference,settings.STORAGE_DIR) if reference else None,'history':[{'action':a.action,'by':a.username,'at':iso_utc(a.created_at),'details':a.details} for a in history]}


class Decision(BaseModel):
    version:int=Field(ge=1)
    action:Literal['acknowledge','false_recognition','resolve']
    note:str=Field('',max_length=2000)


@router.post('/api/camera-access/alerts/{identity}/decision',dependencies=[Depends(require_upload_csrf)])
async def decision(identity:UUID,body:Decision,db=Depends(get_db),user:User=Depends(admin)):
    r=await db.get(Passage,identity,with_for_update=True)
    if not r or not r.alerted_at:raise HTTPException(404,'Alert not found.')
    if r.version!=body.version:raise HTTPException(409,'Alert changed. Reload before deciding.')
    if r.status not in ('new','acknowledged'):raise HTTPException(409,'This alert is already resolved.')
    if body.action=='acknowledge':
        if r.status=='acknowledged':return {'status':r.status,'version':r.version}
        r.status='acknowledged';r.acknowledged_by=user.id;r.acknowledged_at=datetime.utcnow()
    else:
        if not body.note.strip():raise HTTPException(422,'Enter a reason for the review decision.')
        r.status='dismissed' if body.action=='false_recognition' else 'resolved'
        r.resolved_by=user.id;r.resolved_at=datetime.utcnow();r.resolution_note=body.note.strip()
    r.version+=1;audit(db,body.action,{'note':body.note,'status':r.status},user,r.id)
    await db.commit();return {'status':r.status,'version':r.version}


@router.get('/api/camera-access/alerts/{identity}/snapshot')
async def snapshot(identity:UUID,db=Depends(get_db)):
    r=await db.get(Passage,identity)
    if not r or not r.alerted_at or not r.snapshot_path:raise HTTPException(404,'No saved image.')
    from backend.core.detection_storage import local_path
    try:path=local_path(r.snapshot_path)
    except (ValueError,OSError):raise HTTPException(404,'Image unavailable.')
    if not path.is_file():raise HTTPException(410,'Image expired; alert history is retained.')
    return FileResponse(path,headers={'Cache-Control':'private, no-store'})

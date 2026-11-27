"""Authoritative, authenticated VMS configuration snapshots; never event-derived."""
import json
from datetime import datetime, timezone, timedelta
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from fastapi import HTTPException
from db_models import Setting, Pipeline, VehiclePipeline
from db_connection import db_manager

KEY='integration.vms_vehicle_configuration'
VEHICLES={'car','truck','bus','motorcycle','vehicle'}
ALLOWED={'faces':{'person','face'},'vehicles':VEHICLES,'plates':{'license_plate'},'mixed':VEHICLES|{'person','face','license_plate'},'legacy':set()}
class CameraConfig(BaseModel):
    model_config=ConfigDict(extra='forbid')
    pipeline_id:str=Field(pattern=r'^[A-Za-z0-9_-]{3,100}$')
    name:str=Field(min_length=1,max_length=255)
    purpose:Literal['faces','vehicles','plates','mixed','legacy']
    mapped_types:list[str]=Field(max_length=100)
    crossing_basis:Literal['plate','vehicle']|None=None
    inference_enabled:bool
    webhook_enabled:bool
    @field_validator('inference_enabled','webhook_enabled',mode='before')
    @classmethod
    def strict_bool(cls,v):
        if type(v) is not bool:raise ValueError('Boolean required')
        return v

class Snapshot(BaseModel):
    model_config=ConfigDict(extra='forbid')
    version:Literal[1]
    revision:datetime
    cameras:list[CameraConfig]=Field(max_length=500)
    @field_validator('revision')
    @classmethod
    def aware(cls,v):
        if v.tzinfo is None:raise ValueError('Timezone required')
        return v.astimezone(timezone.utc)

def effective(c):
    targets=set(c.mapped_types)
    if not targets <= ALLOWED[c.purpose] or (c.purpose!='legacy' and not targets):
        raise ValueError('Mapping does not match processing purpose')
    vehicle=targets & (VEHICLES|{'license_plate'})
    if c.crossing_basis:
        if c.purpose not in ('vehicles','plates','mixed'):raise ValueError('Crossing line requires vehicle processing')
        vehicle &= {'license_plate'} if c.crossing_basis=='plate' else VEHICLES
    has_plate='license_plate' in vehicle;has_vehicle=bool(vehicle & VEHICLES)
    mode='both' if has_plate and has_vehicle else 'plates' if has_plate else 'vehicles'
    enabled=bool(vehicle) and c.inference_enabled and c.webhook_enabled
    reason=('Legacy VMS mode; vehicle processing off' if c.purpose=='legacy' else
            'Face processing; vehicle acceptance is off' if not vehicle else
            'AI disabled in VMS' if not c.inference_enabled else
            'Webhook disabled in VMS' if not c.webhook_enabled else 'Managed by VMS')
    return {'purpose':c.purpose,'enabled':enabled,'processing_purpose':mode,'reason':reason,'name':c.name}

async def metadata(db):
    row=await db.scalar(select(Setting).where(Setting.key==KEY))
    return json.loads(row.value) if row else {}

async def apply_snapshot(snapshot):
    if snapshot.revision > datetime.now(timezone.utc)+timedelta(minutes=5):
        raise HTTPException(422,'VMS clock is ahead; check source time')
    ids=[c.pipeline_id for c in snapshot.cameras]
    if len(ids)!=len(set(ids)):raise HTTPException(422,'Duplicate pipeline ID')
    try: configs={c.pipeline_id:effective(c) for c in snapshot.cameras}
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    async with db_manager.get_session() as db:
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('vms-vehicle-config-sync',0))"))
        old=await metadata(db)
        if old and snapshot.revision <= datetime.fromisoformat(old['revision']):
            return {'status':'unchanged','pipelines':len(old.get('cameras',{}))}
        # Deletions disable acceptance; historical sightings and camera records remain.
        for pid in set(old.get('cameras',{}))-set(configs):
            row=await db.get(VehiclePipeline,pid)
            if row:row.enabled=False
        for c in snapshot.cameras:
            await db.execute(insert(Pipeline).values(pipeline_id=c.pipeline_id,location_name=c.name,total_detections=0,is_active=1).on_conflict_do_nothing(index_elements=['pipeline_id']))
            row=await db.get(VehiclePipeline,c.pipeline_id)
            if row is None:
                row=VehiclePipeline(pipeline_id=c.pipeline_id,ocr_profile='en',country='LB');db.add(row)
            desired=configs[c.pipeline_id]
            if row.enabled!=desired['enabled'] or row.processing_purpose!=desired['processing_purpose']:
                row.enabled=desired['enabled'];row.processing_purpose=desired['processing_purpose'];row.updated_at=datetime.utcnow()
        value={'revision':snapshot.revision.isoformat(),'received_at':datetime.now(timezone.utc).isoformat(),'cameras':configs}
        await db.execute(insert(Setting).values(key=KEY,value=json.dumps(value),value_type='json',category='integration',description='Receiver configuration synchronized from VMS',is_sensitive=False,is_readonly=True).on_conflict_do_update(index_elements=['key'],set_={'value':json.dumps(value),'updated_at':datetime.utcnow()}))
    return {'status':'synchronized','pipelines':len(configs)}

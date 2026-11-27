"""Admin vehicle investigation workspace. Every decision is explicit and audited."""
import asyncio
import os
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, func, or_, case
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from config import settings
from db_connection import get_db
from db_models import (KnownVehicle, VehicleSighting, VehiclePipeline, VehiclePersonLink,
                       VehicleAudit, VehicleMatchAlert, Pipeline, Identity, IdentityImage, IdentityType, IdentityStatus)
from backend.auth.auth_service import require_admin
from backend.vehicles.common import (plate_key, image_from_bytes, save_image, image_path,
                                     jpeg_bytes, vision_request, MAX_IMAGE_BYTES, EMBEDDING_VERSION)
from backend.vehicles.export import workbook, crossing_direction
from backend.vehicles.matching import digits_key, full_plate_key, raw_ocr_text, sighting_digits
from backend.vehicles.alerts import reconcile_alerts, notify_alerts
from backend.vehicles.ocr_state import ocr_fields, preserve_original, record_correction, notify_sighting
from backend.vehicles.retention import EXPIRED_KEY
from backend.utils.path_utils import path_to_url


def csrf(request: Request):
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and not request.headers.get('authorization'):
        if request.headers.get('x-requested-with', '').lower() != 'xmlhttprequest':
            raise HTTPException(403, 'CSRF header required.')


admin = require_admin()
router = APIRouter(prefix='/api/vehicles', tags=['Vehicles'], dependencies=[Depends(admin), Depends(csrf)])


def audit(db, user, kind, identity, action, details):
    db.add(VehicleAudit(entity_type=kind, entity_id=str(identity), action=action,
                        actor_id=user['id'], details=details))


def utc(value):
    return value.isoformat() + 'Z' if value else None


def known_json(v):
    return {key: getattr(v, key) for key in ('name', 'plate', 'country', 'make', 'model', 'color', 'year', 'notes', 'archived', 'version', 'wanted')} | {
        'id': str(v.id), 'photo_url': f'/api/vehicles/known/{v.id}/photo' if v.photo_path else None,
        'created_at': utc(v.created_at), 'updated_at': utc(v.updated_at)}


async def person_records(db, people):
    ids = [p.id for p in people]
    primary = dict((await db.execute(select(IdentityImage.identity_id, IdentityImage.storage_path)
        .where(IdentityImage.identity_id.in_(ids), IdentityImage.is_primary.is_(True)))).all()) if ids else {}
    return {p.id: {'id': str(p.id), 'name': p.display_name or 'Unnamed person',
        'person_code': p.person_code, 'status': p.status.value,
        'photo_url': path_to_url(primary.get(p.id) or p.best_snapshot_path, settings.STORAGE_DIR)
            if primary.get(p.id) or p.best_snapshot_path else None} for p in people}


async def owners_for(db, vehicle_ids):
    ids = list({v for v in vehicle_ids if v})
    if not ids:
        return {}
    rows = (await db.execute(select(VehiclePersonLink.vehicle_id, Identity).join(
        Identity, Identity.id == VehiclePersonLink.identity_id).where(
        VehiclePersonLink.vehicle_id.in_(ids), VehiclePersonLink.active.is_(True),
        VehiclePersonLink.relationship_type == 'registered_owner').order_by(
        VehiclePersonLink.created_at, VehiclePersonLink.id))).all()
    people = await person_records(db, list({p.id: p for _, p in rows}.values()))
    result = {}
    for vehicle, person in rows:
        if people[person.id] not in result.setdefault(vehicle, []):
            result[vehicle].append(people[person.id])
    return result


async def set_owners(db, record, ids, user):
    # Called inside the vehicle save transaction, after locking/version validation.
    # Omitted/null preserves existing ownership; [] explicitly removes owners.
    if ids is None:
        return
    desired = set(ids)
    links = (await db.scalars(select(VehiclePersonLink).where(
        VehiclePersonLink.vehicle_id == record.id, VehiclePersonLink.active.is_(True),
        VehiclePersonLink.relationship_type == 'registered_owner'))).all()
    current = {link.identity_id for link in links if link.identity_id}
    added = desired - current
    if added and record.archived:
        raise HTTPException(422, 'Unarchive the vehicle before adding an owner.')
    people = (await db.scalars(select(Identity).where(Identity.id.in_(added))
        .order_by(Identity.id).with_for_update(read=True))).all() if added else []
    if len(people) != len(added) or any(p.type != IdentityType.KNOWN or
        p.status not in (IdentityStatus.ACTIVE, IdentityStatus.PROMOTED) or p.merged_into_id for p in people):
        raise HTTPException(422, 'Select a current, active known person as owner.')
    for link in links:
        if link.identity_id not in desired:
            link.active = False
            audit(db, user, 'known_vehicle', record.id, 'person_link_revoked',
                  {'link_id': str(link.id), 'source': 'vehicle_owner_form'})
    for person in people:
        link = VehiclePersonLink(vehicle_id=record.id, identity_id=person.id,
            identity_name=person.display_name or str(person.id), historical_identity_id=person.id,
            relationship_type='registered_owner', evidence='Owner selected by operator in vehicle form.',
            reviewed_by=user['id'])
        db.add(link)
        await db.flush()
        audit(db, user, 'known_vehicle', record.id, 'person_linked', {
            'link_id': str(link.id), 'identity_id': str(person.id),
            'relationship_type': 'registered_owner', 'source': 'vehicle_owner_form'})
    await db.flush()


def sighting_json(s, name=None, similarity=None):
    result = {key: getattr(s, key) for key in ('pipeline_id', 'vehicle_type', 'track_id', 'country', 'plate', 'plate_score',
              'review_state', 'processing_state', 'error_code', 'attempts', 'version', 'ocr_profile')}
    result.update(id=str(s.id), captured_at=utc(s.captured_at), received_at=utc(s.received_at),
                  known_vehicle_id=str(s.known_vehicle_id) if s.known_vehicle_id else None,
                  known_vehicle_name=name, image_url=f'/api/vehicles/sightings/{s.id}/image/vehicle',
                  scene_url=f'/api/vehicles/sightings/{s.id}/image/scene',
                  plate_url=f'/api/vehicles/sightings/{s.id}/image/plate' if s.plate_path else None)
    result.update(ocr_fields(s))
    result['plate'] = result['effective_plate']
    expired = (s.ocr_result or {}).get(EXPIRED_KEY)
    result['images_expired_at'] = expired
    if expired:
        result.update(image_url=None, scene_url=None, plate_url=None)
    # Older sightings have no crossing metadata; do not infer their direction.
    raw = s.ocr_result if isinstance(s.ocr_result, dict) else {}
    source = raw.get('source_detection', {})
    crossing = source.get('crossing', {}) if isinstance(source, dict) else {}
    if not isinstance(crossing, dict):
        crossing = {}
    result['crossing_direction'] = crossing_direction(s.ocr_result)
    result['crossing_motion'] = crossing.get('motion') if crossing.get('motion') in ('up', 'down') else None
    result['crossing_basis'] = crossing.get('basis') if crossing.get('basis') in ('plate', 'vehicle') else None
    if similarity is not None:
        result['visual_similarity'] = round(float(similarity), 4)
        result['match_type'] = 'possible_visual_match'
    return result


class KnownWrite(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    plate: str = Field(min_length=1, max_length=64)
    country: str = Field(pattern=r'^[A-Za-z]{2,8}$')
    make: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=80)
    color: str | None = Field(default=None, max_length=60)
    year: int | None = Field(default=None, ge=1886, le=2100)
    notes: str | None = Field(default=None, max_length=5000)
    archived: bool = False
    wanted: bool = False
    version: int | None = Field(default=None, ge=1)
    owner_ids: list[UUID] | None = Field(default=None, max_length=20)

    @field_validator('owner_ids')
    @classmethod
    def unique_owners(cls, value):
        if value is not None and len(value) != len(set(value)):
            raise ValueError('Select each owner only once.')
        return value

    @field_validator('name', 'plate')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('Value cannot be blank.')
        return value.strip()


async def locked_known(db, identity, version=None):
    record = await db.scalar(select(KnownVehicle).where(KnownVehicle.id == identity).with_for_update())
    if not record:
        raise HTTPException(404, 'Known car not found.')
    if version is not None and record.version != version:
        raise HTTPException(409, 'This record changed. Reload it before saving.')
    return record


@router.get('/known')
async def known_list(q: str = Query('', max_length=160), page: int = Query(1, ge=1),
                     page_size: int = Query(24, ge=1, le=100), archived: bool = False, db: AsyncSession = Depends(get_db)):
    filters = [KnownVehicle.archived == archived]
    if q.strip():
        filters.append(or_(KnownVehicle.name.icontains(q.strip(), autoescape=True),
                           KnownVehicle.plate_key.contains(plate_key(q), autoescape=True)))
    total = await db.scalar(select(func.count()).select_from(KnownVehicle).where(*filters))
    rows = (await db.scalars(select(KnownVehicle).where(*filters).order_by(KnownVehicle.updated_at.desc(), KnownVehicle.id)
                            .offset((page-1)*page_size).limit(page_size))).all()
    owners = await owners_for(db, [v.id for v in rows])
    return {'items': [known_json(v) | {'owners': owners.get(v.id, [])} for v in rows], 'total': total, 'page': page, 'page_size': page_size}


@router.post('/known', status_code=201)
async def known_create(body: KnownWrite, db: AsyncSession = Depends(get_db), user=Depends(admin)):
    values = body.model_dump(exclude={'version', 'owner_ids'})
    values['country'] = body.country.upper()
    values['plate_key'] = plate_key(body.plate)
    values['full_plate_key'] = full_plate_key(body.plate)
    values['digits_key'] = digits_key(body.plate)
    if body.wanted and not values['digits_key']:
        raise HTTPException(422, 'Wanted plates require digits from one script; mixed Arabic/English digits need correction.')
    values['wanted_since'] = datetime.utcnow() if body.wanted else None
    if not values['plate_key']:
        raise HTTPException(422, 'Plate must contain letters or numbers.')
    record = KnownVehicle(**values)
    db.add(record)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, 'That country and plate already exist in Known Cars.') from exc
    await set_owners(db, record, body.owner_ids, user)
    audit(db, user, 'known_vehicle', record.id, 'created', known_json(record))
    return known_json(record) | {'owners': (await owners_for(db, [record.id])).get(record.id, [])}


@router.put('/known/{identity}')
async def known_update(identity: UUID, body: KnownWrite, db: AsyncSession = Depends(get_db), user=Depends(admin)):
    if body.version is None:
        raise HTTPException(422, 'Record version is required.')
    record = await locked_known(db, identity, body.version)
    before = known_json(record)
    for key, value in body.model_dump(exclude={'version', 'owner_ids'}).items():
        setattr(record, key, value)
    record.country = body.country.upper()
    record.plate_key = plate_key(body.plate)
    record.full_plate_key = full_plate_key(body.plate)
    record.digits_key = digits_key(body.plate)
    if body.wanted and not record.digits_key:
        raise HTTPException(422, 'Wanted plates require digits from one script; mixed Arabic/English digits need correction.')
    if body.wanted and (not before.get('wanted') or before['plate'] != body.plate or before['country'] != body.country.upper()):
        record.wanted_since = datetime.utcnow()
    elif not body.wanted:
        record.wanted_since = None
    if not record.plate_key:
        raise HTTPException(422, 'Plate must contain letters or numbers.')
    record.updated_at = datetime.utcnow()
    record.version += 1
    try:
        await db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, 'That country and plate already exist in Known Cars.') from exc
    await set_owners(db, record, body.owner_ids, user)
    audit(db, user, 'known_vehicle', record.id, 'updated', {'before': before, 'after': known_json(record)})
    return known_json(record) | {'owners': (await owners_for(db, [record.id])).get(record.id, [])}


@router.get('/known/{identity}')
async def known_detail(identity: UUID, db: AsyncSession = Depends(get_db)):
    record = await db.get(KnownVehicle, identity)
    if not record:
        raise HTTPException(404, 'Known car not found.')
    links = (await db.execute(select(VehiclePersonLink, func.coalesce(Identity.display_name, VehiclePersonLink.identity_name)).outerjoin(Identity, Identity.id == VehiclePersonLink.identity_id)
                             .where(VehiclePersonLink.vehicle_id == identity).order_by(VehiclePersonLink.created_at.desc()))).all()
    return known_json(record) | {'owners': (await owners_for(db, [record.id])).get(record.id, []), 'people': [{'id': str(link.id), 'identity_id': str(link.identity_id) if link.identity_id else None, 'name': name,
            'relationship_type': link.relationship_type, 'evidence': link.evidence, 'active': bool(link.active and link.identity_id),
            'created_at': utc(link.created_at)} for link, name in links]}


@router.post('/known/{identity}/photo')
async def known_photo(identity: UUID, version: int = Form(...), photo: UploadFile = File(...),
                      db: AsyncSession = Depends(get_db), user=Depends(admin)):
    record = await locked_known(db, identity, version)
    try:
        image = await asyncio.to_thread(image_from_bytes, await photo.read(MAX_IMAGE_BYTES+1))
    except (ValueError, OSError) as exc:
        raise HTTPException(422, 'Provide a valid JPEG/PNG image up to 20 MB.') from exc
    old = record.photo_path
    record.photo_path = await asyncio.to_thread(save_image, image, 'known')
    record.version += 1
    record.updated_at = datetime.utcnow()
    audit(db, user, 'known_vehicle', identity, 'photo_updated', {'before': old, 'after': record.photo_path})
    return known_json(record)


@router.get('/known/{identity}/photo')
async def get_photo(identity: UUID, db: AsyncSession = Depends(get_db)):
    record = await db.get(KnownVehicle, identity)
    if not record or not record.photo_path or not image_path(record.photo_path).is_file():
        raise HTTPException(404, 'Reference photo unavailable.')
    return FileResponse(image_path(record.photo_path), media_type='image/jpeg', headers={'Cache-Control': 'private, no-cache'})


@router.get('/people')
async def people(q: str = Query(..., min_length=2, max_length=100), db: AsyncSession = Depends(get_db)):
    if len(q.strip()) < 2:
        return {'items': []}
    rows = (await db.scalars(select(Identity).where(Identity.type == IdentityType.KNOWN,
            Identity.status.in_([IdentityStatus.ACTIVE, IdentityStatus.PROMOTED]), Identity.merged_into_id.is_(None),
            or_(Identity.display_name.icontains(q.strip(), autoescape=True),
                Identity.person_code.icontains(q.strip(), autoescape=True)))
            .order_by(Identity.display_name, Identity.id).limit(20))).all()
    return {'items': list((await person_records(db, rows)).values())}


@router.get('/people/{identity}')
async def person_detail(identity: UUID, db: AsyncSession = Depends(get_db)):
    person = await db.get(Identity, identity)
    if not person or person.type != IdentityType.KNOWN or person.status not in (
            IdentityStatus.ACTIVE, IdentityStatus.PROMOTED) or person.merged_into_id:
        raise HTTPException(404, 'Known person is unavailable. Search for a current person.')
    return (await person_records(db, [person]))[person.id]


class PersonLinkWrite(BaseModel):
    identity_id: UUID
    relationship_type: Literal['registered_owner', 'driver', 'associated']
    evidence: str = Field(min_length=3, max_length=2000)


@router.post('/known/{identity}/people', status_code=201)
async def link_person(identity: UUID, body: PersonLinkWrite, db: AsyncSession = Depends(get_db), user=Depends(admin)):
    record = await locked_known(db, identity)
    person = await db.get(Identity, body.identity_id)
    if record.archived or not person or person.type != IdentityType.KNOWN or person.status not in (IdentityStatus.ACTIVE, IdentityStatus.PROMOTED) or person.merged_into_id:
        raise HTTPException(422, 'Select an active Known Car and a known, active person.')
    if not body.evidence.strip():
        raise HTTPException(422, 'Explain the evidence for this association.')
    exists = await db.scalar(select(VehiclePersonLink.id).where(VehiclePersonLink.vehicle_id == identity,
                            VehiclePersonLink.identity_id == body.identity_id, VehiclePersonLink.active.is_(True),
                            VehiclePersonLink.relationship_type == body.relationship_type))
    if exists:
        raise HTTPException(409, 'This person is already linked. Revoke the existing link first to change it.')
    link = VehiclePersonLink(vehicle_id=identity, **body.model_dump(), reviewed_by=user['id'],
                             identity_name=person.display_name or str(person.id), historical_identity_id=person.id)
    db.add(link)
    record.version += 1
    record.updated_at = datetime.utcnow()
    await db.flush()
    audit(db, user, 'known_vehicle', identity, 'person_linked', {'link_id': str(link.id), **body.model_dump(mode='json')})
    return {'id': str(link.id)}


@router.post('/known/{identity}/people/{link_id}/revoke')
async def revoke_person(identity: UUID, link_id: UUID, db: AsyncSession = Depends(get_db), user=Depends(admin)):
    record = await locked_known(db, identity)
    link = await db.get(VehiclePersonLink, link_id)
    if not link or link.vehicle_id != identity:
        raise HTTPException(404, 'Association not found.')
    if link.active:
        record.version += 1
        record.updated_at = datetime.utcnow()
    link.active = False
    audit(db, user, 'known_vehicle', identity, 'person_link_revoked', {'link_id': str(link.id)})
    return {'status': 'revoked'}


def query_filters(start: datetime | None = None, end: datetime | None = None,
                  pipeline_id: str | None = Query(None, max_length=255), plate: str = Query('', max_length=64),
                  known_vehicle_id: UUID | None = None,
                  review: Literal['pending','confirmed','rejected','unreadable'] | None = None,
                  processing: Literal['pending','processing','done','failed'] | None = None,
                  readability: Literal['readable','unreadable'] | None = None,
                  vehicle_type: Literal['car','truck','bus','motorcycle','vehicle','license_plate'] | None = None,
                  ids: list[UUID] | None = Query(None, max_length=200)):
    filters = []
    if ids is not None:
        filters.append(VehicleSighting.id.in_(ids))
    for value in (start, end):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise HTTPException(422, 'Date/time filters must include a timezone.')
    if start and end and start > end:
        raise HTTPException(422, 'From must precede To.')
    if start:
        filters.append(VehicleSighting.captured_at >= start.astimezone(timezone.utc).replace(tzinfo=None))
    if end:
        filters.append(VehicleSighting.captured_at <= end.astimezone(timezone.utc).replace(tzinfo=None))
    for field, value in ((VehicleSighting.pipeline_id,pipeline_id),(VehicleSighting.known_vehicle_id,known_vehicle_id),
                         (VehicleSighting.review_state,review),(VehicleSighting.processing_state,processing),
                         (VehicleSighting.vehicle_type,vehicle_type)):
        if value is not None:
            filters.append(field == value)
    if readability == 'readable':
        filters += [VehicleSighting.plate.is_not(None), func.trim(VehicleSighting.plate) != '']
    elif readability == 'unreadable':
        filters.append(or_(VehicleSighting.plate.is_(None), func.trim(VehicleSighting.plate) == ''))
    if plate_key(plate):
        filters.append(VehicleSighting.plate_key.contains(plate_key(plate), autoescape=True))
    return filters


@router.get('/sightings')
async def sightings(filters=Depends(query_filters), page: int = Query(1, ge=1), page_size: int = Query(24, ge=1, le=100),
                    db: AsyncSession = Depends(get_db)):
    stats = (await db.execute(select(func.count(),
        func.count().filter(VehicleSighting.review_state == 'confirmed'),
        func.count().filter(VehicleSighting.review_state == 'pending'),
        func.count().filter(VehicleSighting.review_state == 'unreadable'),
        func.count().filter(VehicleSighting.processing_state == 'failed')).select_from(VehicleSighting).where(*filters))).one()
    rows = (await db.execute(select(VehicleSighting, KnownVehicle.name).outerjoin(KnownVehicle)
        .where(*filters).order_by(VehicleSighting.captured_at.desc(), VehicleSighting.id)
        .offset((page-1)*page_size).limit(page_size))).all()
    owners = await owners_for(db, [s.known_vehicle_id for s,n in rows if s.review_state == 'confirmed'])
    return {'items': [sighting_json(s,n) | {'known_vehicle_owners': owners.get(s.known_vehicle_id, []) if s.review_state == 'confirmed' else []} for s,n in rows], 'total': stats[0], 'page': page, 'page_size': page_size,
            'stats': dict(zip(('total','confirmed','pending','unreadable','failed'),stats))}


@router.get('/sightings/{identity}')
async def sighting_detail(identity: UUID, db: AsyncSession = Depends(get_db)):
    row = await db.get(VehicleSighting, identity)
    if not row:
        raise HTTPException(404, 'Sighting not found.')
    matches = []
    if row.plate_key:
        matches = (await db.scalars(select(KnownVehicle).where(KnownVehicle.country == row.country,
            KnownVehicle.full_plate_key == full_plate_key(row.plate), KnownVehicle.archived.is_(False)))).all()
    owners = await owners_for(db, [v.id for v in matches] + [row.known_vehicle_id])
    candidates = [known_json(v) | {'owners': owners.get(v.id, [])} for v in matches if str(v.id) not in (row.rejected_vehicle_ids or [])]
    history = (await db.scalars(select(VehicleAudit).where(VehicleAudit.entity_type == 'sighting', VehicleAudit.entity_id == str(identity))
                               .order_by(VehicleAudit.created_at.desc()).limit(50))).all()
    raw = row.ocr_result or {}
    return sighting_json(row) | {'known_vehicle_owners': owners.get(row.known_vehicle_id, []) if row.review_state == 'confirmed' else [], 'plate_candidates': [{'lines': p.get('ocr',{}).get('lines',[]),
            'ocr_mode': p.get('ocr', {}).get('mode'),
            'ocr_device': p.get('ocr', {}).get('device'),
            'ocr_raw_text': p.get('ocr', {}).get('raw_text'),
            'ocr_reading_status': p.get('ocr', {}).get('reading_status'),
            'parsing': p.get('parsing', {}), 'ocr_model': p.get('ocr', {}).get('model'),
            'detection_score': p.get('detection_score'), 'image_url': None if raw.get(EXPIRED_KEY) else f'/api/vehicles/sightings/{identity}/image/plate?candidate={i}'}
            for i,p in enumerate(raw.get('plates',[]))], 'reference_candidates': candidates,
            'history': [{'action': h.action, 'created_at': utc(h.created_at), 'details': h.details} for h in history]}


@router.get('/sightings/{identity}/image/{kind}')
async def sighting_image(identity: UUID, kind: Literal['vehicle','scene','plate'], candidate: int = Query(0, ge=0, le=2),
                         db: AsyncSession = Depends(get_db)):
    row = await db.get(VehicleSighting, identity)
    if not row:
        raise HTTPException(404, 'Sighting not found.')
    if (row.ocr_result or {}).get(EXPIRED_KEY):
        raise HTTPException(410, 'Captured images expired under the image retention policy. Plate and alert history are preserved.')
    path = getattr(row, kind+'_path')
    if kind == 'plate':
        items = (row.ocr_result or {}).get('plates',[])
        if candidate < len(items):
            path = items[candidate].get('image_path')
    if not path or not image_path(path).is_file():
        raise HTTPException(404, 'Image unavailable.')
    return FileResponse(image_path(path), media_type='image/jpeg', headers={'Cache-Control':'private, no-cache'})


class ReviewWrite(BaseModel):
    ocr_edit: bool = False
    version: int = Field(ge=1)
    decision: Literal['confirm','reject','unreadable']
    plate: str | None = Field(default=None, max_length=64)
    country: str = Field(default='LB', pattern=r'^[A-Za-z]{2,8}$')
    known_vehicle_id: UUID | None = None
    note: str = Field(default='', max_length=2000)


@router.post('/sightings/{identity}/review')
async def review_sighting(identity: UUID, body: ReviewWrite, db: AsyncSession = Depends(get_db), user=Depends(admin)):
    row = await db.scalar(select(VehicleSighting).where(VehicleSighting.id == identity).with_for_update())
    if not row:
        raise HTTPException(404, 'Sighting not found.')
    if row.version != body.version:
        raise HTTPException(409, 'Sighting changed. Reload before reviewing.')
    before = sighting_json(row)
    if body.ocr_edit and body.decision != 'confirm':
        raise HTTPException(422, 'OCR edits must confirm the plate review.')
    row.ocr_result = preserve_original(row.ocr_result)
    if body.decision == 'confirm':
        key = plate_key(body.plate)
        if not key:
            raise HTTPException(422, 'Enter the plate you verified in the image.')
        known = await db.get(KnownVehicle, body.known_vehicle_id) if body.known_vehicle_id else None
        if body.known_vehicle_id and (not known or known.archived):
            raise HTTPException(422, 'Known Car is unavailable.')
        if known and (known.full_plate_key != full_plate_key(body.plate) or known.country != body.country.upper()):
            raise HTTPException(422, 'Plate and country must match the selected Known Car.')
        value = body.plate.strip()
        if body.ocr_edit or value != (before['effective_plate'] or '').strip():
            record_correction(row, value, user)
        row.plate, row.plate_key, row.country = value, key, body.country.upper()
        row.known_vehicle_id = known.id if known else None
        row.review_state = 'confirmed'
    elif body.decision == 'reject':
        rejected = body.known_vehicle_id or row.known_vehicle_id
        if rejected:
            if not await db.get(KnownVehicle, rejected):
                raise HTTPException(422, 'Known Car is unavailable.')
            row.rejected_vehicle_ids = sorted(set(row.rejected_vehicle_ids or []) | {str(rejected)})
        row.known_vehicle_id = None
        row.review_state = 'rejected'
    else:
        row.review_state = 'unreadable'
        row.known_vehicle_id = None
        row.plate = row.plate_key = None
    row.version += 1
    alert_ids = await reconcile_alerts(db, row)
    audit(db, user, 'sighting', identity, body.decision, {'before': before, 'after': sighting_json(row), 'note': body.note,
        'ocr_edit': body.ocr_edit, 'actor_username': user.get('username')})
    response = sighting_json(row) | {'known_vehicle_owners': (await owners_for(db, [row.known_vehicle_id])).get(row.known_vehicle_id, []) if row.review_state == 'confirmed' else []}
    update = (row.id, row.version, row.pipeline_id)
    await db.commit()
    await notify_alerts(alert_ids)
    await notify_sighting(*update)
    return response


@router.post('/sightings/{identity}/retry')
async def retry_sighting(identity: UUID, db: AsyncSession = Depends(get_db), user=Depends(admin)):
    row = await db.scalar(select(VehicleSighting).where(VehicleSighting.id == identity).with_for_update())
    if not row:
        raise HTTPException(404, 'Sighting not found.')
    if (row.ocr_result or {}).get(EXPIRED_KEY):
        raise HTTPException(409, 'Captured images have expired; OCR cannot be retried.')
    if row.processing_state != 'failed':
        raise HTTPException(409, 'Only failed jobs can be retried here.')
    row.processing_state, row.attempts, row.error_code = 'pending', 0, None
    row.next_attempt_at = datetime.utcnow()
    audit(db, user, 'sighting', identity, 'retry', {})
    return {'status': 'queued'}


@router.post('/search/image')
async def search_image(photo: UploadFile = File(...), profile: Literal['ar','en','latin'] = 'en',
                       country: str = Query('LB', pattern=r'^[A-Za-z]{2,8}$'), filters=Depends(query_filters),
                       db: AsyncSession = Depends(get_db)):
    try:
        image = await asyncio.to_thread(image_from_bytes, await photo.read(MAX_IMAGE_BYTES+1))
        result = await vision_request('analyze', await asyncio.to_thread(jpeg_bytes, image), profile)
    except (ValueError, OSError) as exc:
        raise HTTPException(422, 'Provide a valid car image up to 20 MB.') from exc
    except Exception as exc:
        raise HTTPException(503, 'Image search is busy or unavailable. Try again shortly.') from exc
    distance = VehicleSighting.embedding.cosine_distance(result['embedding'])
    rows = (await db.execute(select(VehicleSighting, KnownVehicle.name, distance.label('distance')).outerjoin(KnownVehicle)
        .where(*filters, VehicleSighting.embedding.is_not(None), VehicleSighting.embedding_version == EMBEDDING_VERSION)
        .order_by(distance, VehicleSighting.id).limit(60))).all()
    keys = {plate_key(' '.join(l.get('text','') for l in p.get('ocr',{}).get('lines',[]))) for p in result.get('plates',[])} - {''}
    exact = []
    if keys:
        exact = (await db.execute(select(VehicleSighting, KnownVehicle.name).outerjoin(KnownVehicle)
           .where(*filters, VehicleSighting.plate_key.in_(keys), VehicleSighting.country == country.upper())
           .order_by(VehicleSighting.captured_at.desc()).limit(100))).all()
    ids = {s.id for s,n in exact}
    return {'plate_matches': [sighting_json(s,n) for s,n in exact],
            'possible_matches': [sighting_json(s,n,max(-1,min(1,1-d))) for s,n,d in rows if s.id not in ids],
            'query_plate_texts': sorted(keys), 'note': 'Visual similarity is a retrieval score, not proof of vehicle identity. OCR plate matches also require review.'}


EXPORT_COLUMNS = {
    'camera': 'Camera', 'captured_at': 'Capture timestamp', 'plate': 'License plate',
    'captured_date': 'Capture date', 'captured_time': 'Capture time',
    'country': 'Country', 'vehicle_type': 'Vehicle type', 'known_car': 'Known Car',
    'direction': 'Direction',
}


@router.get('/export.xlsx')
@router.get('/export.csv')
async def export_report(request: Request, filters=Depends(query_filters),
                        pipeline_ids: list[str] | None = Query(None, max_length=200),
                        columns: list[str] | None = Query(None, max_length=24),
                        report_timezone: str = Query('Asia/Beirut', max_length=100),
                        scope: Literal['all','confirmed'] = 'all',
                        require_plate_crop: bool = False,
                        db: AsyncSession = Depends(get_db), user=Depends(admin)):
    import csv
    from io import StringIO
    labels = {**EXPORT_COLUMNS, 'raw_ocr':'Original OCR', 'original_ocr':'Original OCR', 'edited_ocr':'Edited OCR', 'effective_plate':'Effective plate', 'correction_status':'Correction status', 'modified_by':'Modified by', 'modified_at':'Modified at', 'confirmed_plate':'Confirmed plate',
        'review_state':'Review status','processing_state':'Processing status','event_id':'Event ID'}
    selected = columns if columns is not None else ['captured_date','captured_time','camera','original_ocr','edited_ocr','effective_plate',
        'confirmed_plate','review_state','processing_state','direction','event_id']
    if 'edited_ocr' in selected and any(k in selected for k in ('original_ocr','raw_ocr')):
        selected = list(selected); selected.remove('edited_ocr')
        original_column = 'original_ocr' if 'original_ocr' in selected else 'raw_ocr'
        selected.insert(selected.index(original_column)+1, 'edited_ocr')
    if not selected or len(set(selected)) != len(selected) or any(c not in labels for c in selected):
        raise HTTPException(422,'Choose distinct supported report columns.')
    try: zone=ZoneInfo(report_timezone)
    except (ZoneInfoNotFoundError,ValueError):raise HTTPException(422,'Choose a valid report timezone.')
    report_filters=list(filters)
    camera_ids = list(dict.fromkeys(pipeline_ids or []))
    if pipeline_ids is not None:
        if not camera_ids or any(not value.strip() or len(value) > 255 for value in camera_ids):
            raise HTTPException(422, 'Select valid cameras for the report.')
        report_filters.append(VehicleSighting.pipeline_id.in_(camera_ids))
    if scope=='confirmed':report_filters.append(VehicleSighting.review_state=='confirmed')
    if require_plate_crop:report_filters.extend([VehicleSighting.plate_path.is_not(None), VehicleSighting.ocr_result[EXPIRED_KEY].astext.is_(None)])
    rows=(await db.execute(select(VehicleSighting,KnownVehicle.name,Pipeline.location_name)
        .outerjoin(KnownVehicle,KnownVehicle.id==VehicleSighting.known_vehicle_id)
        .outerjoin(Pipeline,Pipeline.pipeline_id==VehicleSighting.pipeline_id).where(*report_filters)
        .order_by(VehicleSighting.captured_at,VehicleSighting.id))).all()
    if not rows:raise HTTPException(422,'No sightings match these export filters.')
    if len(rows)>1048575 and request.url.path.endswith('.xlsx'):
        raise HTTPException(422,'Excel row limit exceeded. Select a smaller date range or use CSV.')
    data=[[labels[c] for c in selected]]
    for sighting,known_name,camera_name in rows:
        captured=sighting.captured_at.replace(tzinfo=timezone.utc) if sighting.captured_at.tzinfo is None else sighting.captured_at
        captured=captured.astimezone(zone)
        confirmed=sighting.plate if sighting.review_state=='confirmed' else ''
        values={'camera':camera_name or sighting.pipeline_id,'captured_at':captured.isoformat(),
            'captured_date':captured.date().isoformat(),'captured_time':captured.strftime('%H:%M:%S'),
            'plate':confirmed,'confirmed_plate':confirmed,'raw_ocr':raw_ocr_text(sighting.ocr_result),
            'review_state':sighting.review_state,'processing_state':sighting.processing_state,
            'event_id':sighting.event_id,'country':sighting.country,'vehicle_type':sighting.vehicle_type,
            'known_car':known_name if sighting.review_state=='confirmed' else '',
            'direction':{'entering':'Entering','leaving':'Leaving'}.get(crossing_direction(sighting.ocr_result),'Unknown')}
        fields = ocr_fields(sighting)
        values.update({k:fields[k] or '' for k in ('original_ocr','edited_ocr','effective_plate','correction_status','modified_by','modified_at')})
        values['raw_ocr'] = fields['original_ocr']
        data.append([values[c] for c in selected])
    audit(db,user,'report','vehicle_sightings','exported',{'rows':len(rows),'scope':scope,
        'filters':dict(request.query_params),'camera_ids':camera_ids,'columns':selected,'timezone':report_timezone})
    if request.url.path.endswith('.csv'):
        buffer=StringIO(newline='');writer=csv.writer(buffer)
        # Prevent spreadsheet formula execution from OCR/operator-controlled values.
        for row in data:
            writer.writerow([("'"+str(v)) if str(v or '').lstrip().startswith(('=','+','-','@')) or str(v or '').startswith(('\t','\r')) else (v if v is not None else '') for v in row])
        contents=buffer.getvalue().encode('utf-8-sig');media='text/csv; charset=utf-8';extension='csv'
    else:
        criteria=[['Field','Value'],['Scope',scope],['Cameras', ', '.join(camera_ids) or request.query_params.get('pipeline_id') or 'All cameras'],['Timezone',report_timezone],['Rows',len(rows)],
            ['Direction','Recorded crossing only; Unknown means no valid direction recorded.'],
            ['Plate text','Raw OCR and operator-confirmed plate are separate; leading zeros stored as text.']]
        contents=await asyncio.to_thread(workbook,[('Vehicle sightings',data),('Report criteria',criteria)])
        media='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';extension='xlsx'
    return Response(contents,media_type=media,headers={'Content-Disposition':f'attachment; filename="vehicle-sightings.{extension}"','Cache-Control':'no-store'})


@router.get('/pipelines')
async def pipelines(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Pipeline,VehiclePipeline).outerjoin(VehiclePipeline,VehiclePipeline.pipeline_id == Pipeline.pipeline_id)
                            .where(Pipeline.is_active == 1).order_by(Pipeline.pipeline_id))).all()
    from backend.vehicles.vms_sync import metadata
    sync = await metadata(db)
    async def worker_health(url):
        if not settings.VEHICLE_PROCESSING_ENABLED or not url:
            return 'disabled'
        try:
            import httpx
            async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                response = await client.get(url.rstrip('/') + '/health/ready')
                return 'ready' if response.status_code == 200 else 'unavailable'
        except Exception:
            return 'unavailable'
    vision, ocr = await asyncio.gather(worker_health(settings.VEHICLE_VISION_URL),
        worker_health(os.environ.get('PLATE_OCR_URL', 'http://plate_ocr:8091')))
    normal = 'ready' if vision == ocr == 'ready' else 'disabled' if vision == ocr == 'disabled' else 'unavailable'
    items = []
    for p, v in rows:
        managed = sync.get('cameras', {}).get(p.pipeline_id)
        purpose = managed.get('purpose') if managed else None
        enabled = bool(v and v.enabled)
        mode = v.processing_purpose if v else 'vehicles'
        effective_ocr = ('Not used for face processing' if purpose == 'faces' else
            'Vehicle processing off' if not enabled else
            'PaddleOCR GPU · single Arabic/Latin reader')
        items.append({'pipeline_id':p.pipeline_id,'name':managed.get('name') if managed else p.location_name or p.pipeline_id,
            'processing_purpose':mode,'enabled':enabled,'ocr_profile':v.ocr_profile if v else 'en','country':v.country if v else 'LB',
            'vms_purpose':purpose,'managed_by_vms':bool(managed),
            'configuration_note':managed.get('reason') if managed else 'Not present in VMS configuration' if sync else 'Awaiting VMS synchronization',
            'effective_ocr':effective_ocr,'worker_status':normal})
    received = sync.get('received_at')
    age = (datetime.now(timezone.utc)-datetime.fromisoformat(received)).total_seconds() if received else None
    return {'worker_status':normal,'items':items,'processing_enabled':settings.VEHICLE_PROCESSING_ENABLED,
            'sync':{'last_received_at':received,'status':'current' if age is not None and age < 60 else 'delayed' if received else 'waiting'}}



class PipelineWrite(BaseModel):
    enabled: bool
    processing_purpose: Literal['vehicles','plates','both'] = 'vehicles'
    ocr_profile: Literal['ar','en','latin'] = 'en'
    country: str = Field(default='LB', pattern=r'^[A-Za-z]{2,8}$')


@router.put('/pipelines/{pipeline_id}')
async def configure_pipeline(pipeline_id: str, body: PipelineWrite, db: AsyncSession = Depends(get_db), user=Depends(admin)):
    from backend.vehicles.vms_sync import metadata
    if await metadata(db):
        raise HTTPException(409, 'Processing settings are managed in VMS. Edit the pipeline there.')
    if not await db.scalar(select(Pipeline.id).where(Pipeline.pipeline_id == pipeline_id)):
        raise HTTPException(404, 'Pipeline not found.')
    row = await db.get(VehiclePipeline,pipeline_id)
    if row is None:
        row = VehiclePipeline(pipeline_id=pipeline_id)
        db.add(row)
    row.enabled,row.ocr_profile,row.country = body.enabled,body.ocr_profile,body.country.upper()
    row.processing_purpose = body.processing_purpose
    row.updated_at = datetime.utcnow()
    audit(db,user,'pipeline',pipeline_id,'vehicle_settings',body.model_dump())
    return {'status':'saved'}

# Wanted-vehicle alerts are independent from plate review decisions.
def alert_json(alert, sighting, vehicle, camera):
    return {'id':str(alert.id),'sighting_id':str(sighting.id),'vehicle_id':str(alert.vehicle_id),
        'status':alert.status,'version':alert.version,'note':alert.note,'created_at':utc(alert.created_at),
        'acknowledged_at':utc(alert.acknowledged_at),'acknowledged_by':alert.acknowledged_by,
        'resolved_at':utc(alert.resolved_at),'resolved_by':alert.resolved_by,
        'digits':alert.digits_key,'wanted_plate':alert.wanted_plate,'wanted_name':alert.wanted_name,
        **ocr_fields(sighting), 'raw_ocr':ocr_fields(sighting)['original_ocr'],'confirmed_plate':sighting.plate if sighting.review_state=='confirmed' else None,
        'review_state':sighting.review_state,'processing_state':sighting.processing_state,
        'camera':camera or sighting.pipeline_id,'captured_at':utc(sighting.captured_at),
        'direction':crossing_direction(sighting.ocr_result),'wanted_active':vehicle.wanted and not vehicle.archived,
        'images_expired_at':(sighting.ocr_result or {}).get(EXPIRED_KEY),
        'plate_url':None if (sighting.ocr_result or {}).get(EXPIRED_KEY) else f'/api/vehicles/sightings/{sighting.id}/image/'+('plate' if sighting.plate_path else 'vehicle'),
        'reference_url':f'/api/vehicles/known/{vehicle.id}/photo' if vehicle.photo_path else None}


@router.get('/alerts')
async def vehicle_alerts(status: Literal['all','new','acknowledged','confirmed','dismissed','no_match']='new',
                         page:int=Query(1,ge=1),page_size:int=Query(30,ge=1,le=100),db:AsyncSession=Depends(get_db)):
    filters=[] if status=='all' else [VehicleMatchAlert.status==status]
    total=await db.scalar(select(func.count()).select_from(VehicleMatchAlert).where(*filters))
    rows=(await db.execute(select(VehicleMatchAlert,VehicleSighting,KnownVehicle,Pipeline.location_name)
        .join(VehicleSighting,VehicleSighting.id==VehicleMatchAlert.sighting_id)
        .join(KnownVehicle,KnownVehicle.id==VehicleMatchAlert.vehicle_id)
        .outerjoin(Pipeline,Pipeline.pipeline_id==VehicleMatchAlert.pipeline_id).where(*filters)
        .order_by(VehicleMatchAlert.created_at.desc(),VehicleMatchAlert.id).offset((page-1)*page_size).limit(page_size))).all()
    new_count=await db.scalar(select(func.count()).select_from(VehicleMatchAlert).where(VehicleMatchAlert.status=='new'))
    return {'items':[alert_json(*r) for r in rows],'total':total,'new_count':new_count,'page':page,'page_size':page_size}


@router.get('/alerts/{identity}')
async def vehicle_alert_detail(identity:UUID,db:AsyncSession=Depends(get_db)):
    row=(await db.execute(select(VehicleMatchAlert,VehicleSighting,KnownVehicle,Pipeline.location_name)
        .join(VehicleSighting,VehicleSighting.id==VehicleMatchAlert.sighting_id)
        .join(KnownVehicle,KnownVehicle.id==VehicleMatchAlert.vehicle_id)
        .outerjoin(Pipeline,Pipeline.pipeline_id==VehicleMatchAlert.pipeline_id)
        .where(VehicleMatchAlert.id==identity))).first()
    if not row:raise HTTPException(404,'Alert not found.')
    return alert_json(*row)


class AlertDecision(BaseModel):
    action: Literal['acknowledge','confirm','dismiss']
    version:int=Field(ge=1)
    note:str=Field(default='',max_length=2000)


@router.post('/alerts/{identity}/decision')
async def alert_decision(identity:UUID,body:AlertDecision,db:AsyncSession=Depends(get_db),user=Depends(admin)):
    initial=await db.get(VehicleMatchAlert,identity)
    if not initial:raise HTTPException(404,'Alert not found.')
    # Same lock order as plate review: sighting, then its alerts.
    sighting=await db.scalar(select(VehicleSighting).where(VehicleSighting.id==initial.sighting_id).with_for_update())
    alert=await db.scalar(select(VehicleMatchAlert).where(VehicleMatchAlert.id==identity).with_for_update().execution_options(populate_existing=True))
    if alert.version!=body.version:raise HTTPException(409,'Alert changed. Refresh before deciding.')
    if alert.status not in ('new','acknowledged'):raise HTTPException(409,'This alert is already resolved.')
    before=alert.status
    if body.action=='acknowledge':
        if alert.status=='new':
            alert.status='acknowledged';alert.acknowledged_at=datetime.utcnow();alert.acknowledged_by=user['id']
    elif body.action=='dismiss':
        if not body.note.strip():raise HTTPException(422,'Enter a reason for dismissing this candidate.')
        alert.status='dismissed';alert.resolved_at=datetime.utcnow();alert.resolved_by=user['id'];alert.note=body.note.strip()
    else:
        vehicle=await db.get(KnownVehicle,alert.vehicle_id)
        if sighting.review_state!='confirmed':raise HTTPException(422,'Review and confirm the plate text before confirming the vehicle match.')
        if (not vehicle.wanted or vehicle.archived or sighting_digits(sighting)!=alert.digits_key or
            vehicle.digits_key!=alert.digits_key or vehicle.country!=sighting.country or str(vehicle.id) in (sighting.rejected_vehicle_ids or [])):
            raise HTTPException(422,'This candidate no longer matches the reviewed plate or active wanted record.')
        other=await db.scalar(select(VehicleMatchAlert.id).where(VehicleMatchAlert.sighting_id==sighting.id,
            VehicleMatchAlert.id!=alert.id,VehicleMatchAlert.status=='confirmed'))
        if other:raise HTTPException(409,'Another candidate was already confirmed for this sighting.')
        alert.status='confirmed';alert.resolved_at=datetime.utcnow();alert.resolved_by=user['id'];alert.note=body.note.strip()
    alert.version+=1
    audit(db,user,'vehicle_alert',identity,body.action,{'previous_status':before,'status':alert.status,'note':body.note})
    return {'id':str(alert.id),'status':alert.status,'version':alert.version}

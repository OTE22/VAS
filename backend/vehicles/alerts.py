"""Persistent candidate alerts. Caller holds the sighting lock; nothing auto-confirms identity."""
from datetime import datetime
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from db_models import KnownVehicle, VehicleMatchAlert, VehicleAudit
from .matching import sighting_digits


async def reconcile_alerts(db, sighting):
    key = sighting_digits(sighting)
    existing = (await db.scalars(select(VehicleMatchAlert).where(
        VehicleMatchAlert.sighting_id == sighting.id).with_for_update())).all()
    rejected = set(sighting.rejected_vehicle_ids or [])
    for alert in existing:
        # An explicit correction or rejection invalidates the candidate, retaining audit history.
        invalid = (sighting.review_state == 'confirmed' and key != alert.digits_key) or sighting.review_state == 'unreadable' or str(alert.vehicle_id) in rejected or (sighting.review_state == 'rejected' and not rejected)
        if invalid and alert.status not in ('dismissed', 'no_match'):
            before = alert.status
            alert.status = 'no_match'; alert.note = 'No match after plate correction or association rejection.'
            alert.resolved_at = datetime.utcnow(); alert.version += 1
            db.add(VehicleAudit(entity_type='vehicle_alert', entity_id=str(alert.id), action='invalidated',
                               details={'previous_status':before,'sighting_id':str(sighting.id)}))
    if key is None:
        return []
    matches = (await db.scalars(select(KnownVehicle).where(
        KnownVehicle.wanted.is_(True), KnownVehicle.archived.is_(False),
        KnownVehicle.digits_key == key, KnownVehicle.country == sighting.country,
        KnownVehicle.wanted_since <= sighting.received_at))).all()
    created = []
    for vehicle in matches:
        if str(vehicle.id) in rejected: continue
        prior = next((a for a in existing if a.vehicle_id == vehicle.id), None)
        if prior and prior.status == 'no_match' and sighting.review_state == 'confirmed':
            prior.status = 'new'; prior.version += 1
            prior.note = ''; prior.resolved_at = None; prior.resolved_by = None
            prior.acknowledged_at = None; prior.acknowledged_by = None
            created.append(str(prior.id))
            db.add(VehicleAudit(entity_type='vehicle_alert',entity_id=str(prior.id),action='reactivated_after_correction',
                details={'sighting_id':str(sighting.id),'vehicle_id':str(vehicle.id)}))
            continue
        statement = insert(VehicleMatchAlert).values(sighting_id=sighting.id,vehicle_id=vehicle.id,
            pipeline_id=sighting.pipeline_id,event_id=sighting.event_id,digits_key=key,
            wanted_plate=vehicle.plate,wanted_name=vehicle.name,status='new').on_conflict_do_nothing(
            constraint='uq_vehicle_alert_passage').returning(VehicleMatchAlert.id)
        identity = await db.scalar(statement)
        if identity:
            created.append(str(identity))
            db.add(VehicleAudit(entity_type='vehicle_alert',entity_id=str(identity),action='created',
                details={'sighting_id':str(sighting.id),'vehicle_id':str(vehicle.id),'match':'exact_digits'}))
    return created


async def notify_alerts(ids):
    if not ids: return
    try:
        from backend.core.websocket_manager import ws_manager
        await ws_manager.broadcast({'type':'vehicle_match_alert','alert_ids':ids}, admin_only=True)
    except Exception:
        # Persistent API polling recovers notifications even if Redis/websocket is unavailable.
        import logging
        logging.getLogger(__name__).warning('Vehicle alert notification deferred; alerts persisted')

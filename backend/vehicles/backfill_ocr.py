"""One-time compatibility backfill. No alerts are generated; --apply is explicit."""
import asyncio
import argparse
import json
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from db_models import VehicleSighting
from db_connection import db_manager
from config import settings
from .ocr_state import preserve_original, original_readings
from .common import plate_key


async def backfill(apply=False):
    cursor=None;result={'apply':apply,'scanned':0,'updated':0,'pending_plates_populated':0}
    while True:
        async with db_manager.get_session() as db:
            query=select(VehicleSighting).where(VehicleSighting.processing_state.in_(['done','failed']))
            if cursor is not None:query=query.where(VehicleSighting.id>cursor)
            query=query.order_by(VehicleSighting.id).limit(200)
            if apply:query=query.with_for_update(skip_locked=True)
            rows=(await db.scalars(query)).all()
            if not rows:break
            for row in rows:
                cursor=row.id;result['scanned']+=1
                raw=preserve_original(row.ocr_result)
                changed=raw!=(row.ocr_result or {})
                readings=original_readings(raw);primary=readings[0] if readings else ''
                populate=(row.review_state=='pending' and not raw.get('manual_correction') and
                    bool(primary.strip()) and len(primary)<=64 and row.plate!=primary)
                if populate:result['pending_plates_populated']+=1
                if changed or populate:
                    result['updated']+=1
                    if apply:
                        row.ocr_result=raw
                        if populate:row.plate=primary;row.plate_key=plate_key(primary) or None
                        row.version+=1
    return result


async def main(apply):
    db_manager.engine=create_async_engine(settings.DATABASE_URL)
    db_manager.session_maker=async_sessionmaker(db_manager.engine,expire_on_commit=False)
    try:print(json.dumps(await backfill(apply)))
    finally:await db_manager.engine.dispose()

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply',action='store_true')
    asyncio.run(main(parser.parse_args().apply))

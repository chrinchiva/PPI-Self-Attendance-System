"""CLI helper: python approve.py list | approve T011 | set-campus LAT LNG [RADIUS]"""
import sys
from sqlalchemy import select
from app.db import SessionLocal, init_db
from app.models import Teacher, Campus
from app.seed import seed

init_db(); seed()
a = sys.argv[1:] or ["list"]
with SessionLocal() as db:
    if a[0] == "list":
        for t in db.scalars(select(Teacher).order_by(Teacher.teacher_code)):
            print(t.teacher_code, t.name, t.status, t.telegram_id or "")
    elif a[0] == "approve":
        t = db.scalar(select(Teacher).where(Teacher.teacher_code == a[1]))
        t.status = "approved"; db.commit(); print("approved", t.name)
    elif a[0] == "set-campus":
        c = db.scalars(select(Campus)).first()
        c.lat, c.lng = float(a[1]), float(a[2])
        if len(a) > 3: c.radius_m = float(a[3])
        db.commit(); print("campus set", c.lat, c.lng, c.radius_m)

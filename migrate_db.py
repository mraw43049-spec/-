"""کپی کامل دیتابیس Postgres قدیمی در دیتابیس جدید و خالی.

متغیرها: OLD_DATABASE_URL (قدیمی) و DATABASE_URL (جدید)
اجرا: python migrate_db.py
دیتابیس قدیمی فقط خوانده می‌شود.
"""
import os
import time

from sqlalchemy import MetaData, create_engine, func, select, text


def make_engine(name):
    url = os.environ.get(name, "").strip()
    if not url.startswith(("postgres://", "postgresql://")):
        raise SystemExit(f"متغیر {name} تنظیم نشده یا آدرس Postgres نیست.")
    return create_engine("postgresql+psycopg://" + url.split("://", 1)[1])


def main():
    old, new = make_engine("OLD_DATABASE_URL"), make_engine("DATABASE_URL")
    if old.url == new.url:
        raise SystemExit("آدرس قدیم و جدید یکی است!")

    meta = MetaData()
    meta.reflect(bind=old)
    if not meta.tables:
        raise SystemExit("دیتابیس قدیمی جدولی ندارد.")

    # ستون‌های شمارنده باید در دیتابیس جدید دوباره شمارنده ساخته شوند
    for table in meta.tables.values():
        for col in table.columns:
            default = col.server_default
            if default is not None and "nextval(" in str(getattr(default, "arg", "")):
                col.server_default = None
                col.autoincrement = True

    # همه‌چیز در یک تراکنش: اگر خطا بدهد، چیزی نصفه نمی‌ماند
    with old.connect() as src, new.begin() as dst:
        meta.create_all(dst)
        for table in meta.sorted_tables:
            if dst.scalar(select(func.count()).select_from(table)):
                raise SystemExit(f"جدول {table.name} در دیتابیس جدید خالی نیست. یک Postgres تازه بساز.")

        for table in meta.sorted_tables:
            total = 0
            result = src.execution_options(stream_results=True).execute(select(table))
            for rows in result.mappings().partitions(1000):
                dst.execute(table.insert(), [dict(r) for r in rows])
                total += len(rows)
            print(f"{table.name}: {total} ردیف", flush=True)

            for col in table.primary_key.columns:
                seq = dst.scalar(
                    text("SELECT pg_get_serial_sequence(:t, :c)"),
                    {"t": f'"{table.name}"', "c": col.name},
                )
                if seq:
                    top = dst.scalar(select(func.max(col)))
                    if top and top > 0:
                        dst.execute(text("SELECT setval(:s, :v)"), {"s": seq, "v": top})

    print("✅ انتقال کامل شد.", flush=True)


if __name__ == "__main__":
    main()
    # منتظر می‌ماند تا Railway اسکریپت را دوباره اجرا نکند
    while True:
        time.sleep(3600)

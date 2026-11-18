from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATA_DIR

engine = create_engine(
    f"sqlite:///{DATA_DIR / 'itm.db'}",
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine, "connect")
def _pragma(conn, _):
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def migrate():
    """Minimal forward migration: add columns that exist in the models but not yet in the database."""
    import logging

    from sqlalchemy import inspect, text
    log = logging.getLogger("itm.db")
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                ddl_type = col.type.compile(dialect=engine.dialect)
                default = ""
                if col.default is not None and getattr(col.default, "is_scalar", False):
                    v = col.default.arg
                    default = f" DEFAULT {int(v) if isinstance(v, bool) else repr(v) if isinstance(v, str) else v}"
                elif col.default is not None and callable(getattr(col.default, "arg", None)):
                    # JSON list/dict defaults (default=list)
                    try:
                        import json
                        default = f" DEFAULT '{json.dumps(col.default.arg(None))}'"
                    except Exception:  # noqa: BLE001
                        default = ""
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl_type}{default}'))
                log.info("Migration: %s.%s hinzugefügt", table.name, col.name)
    _user_reports_host_optional()


def _user_reports_host_optional():
    """user_reports.host_id war NOT NULL; für allgemeine (host-lose) Tickets muss es nullbar sein. SQLite kann ein
    NOT NULL nicht per ALTER lösen, daher einmalig die Tabelle neu aufbauen (nichts verweist per FK auf sie)."""
    import logging

    from sqlalchemy import inspect, text
    log = logging.getLogger("itm.db")
    insp = inspect(engine)
    if not insp.has_table("user_reports"):
        return
    cols = insp.get_columns("user_reports")
    hid = next((c for c in cols if c["name"] == "host_id"), None)
    if not hid or hid.get("nullable", True):
        return  # bereits nullbar (oder frische DB)
    names = [c["name"] for c in cols]
    defs = []
    for c in cols:
        line = f'"{c["name"]}" {c["type"].compile(dialect=engine.dialect)}'
        if c.get("primary_key"):
            line += " PRIMARY KEY"
        elif c["name"] != "host_id" and not c.get("nullable", True):
            line += " NOT NULL"
        defs.append(line)
    defs.append('FOREIGN KEY("host_id") REFERENCES hosts(id) ON DELETE SET NULL')
    collist = ", ".join(f'"{n}"' for n in names)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS _user_reports_new"))
        conn.execute(text(f'CREATE TABLE _user_reports_new ({", ".join(defs)})'))
        conn.execute(text(f'INSERT INTO _user_reports_new ({collist}) SELECT {collist} FROM user_reports'))
        conn.execute(text("DROP TABLE user_reports"))
        conn.execute(text("ALTER TABLE _user_reports_new RENAME TO user_reports"))
        conn.execute(text('CREATE INDEX IF NOT EXISTS ix_user_reports_host_id ON user_reports (host_id)'))
        conn.execute(text('CREATE INDEX IF NOT EXISTS ix_user_reports_customer_id ON user_reports (customer_id)'))
    log.info("Migration: user_reports.host_id auf optional umgestellt (Tabelle neu aufgebaut)")

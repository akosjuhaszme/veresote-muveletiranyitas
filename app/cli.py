"""Koordinátor-fiókok kezelése parancssorból.

    python -m app.cli add-user <név> [--admin] [--generate]
    python -m app.cli passwd <név>
    python -m app.cli delete-user <név>
    python -m app.cli list-users
    python -m app.cli purge            # megőrzési idő utáni törlés azonnal
    python -m app.cli zello-check      # a Zello kapcsolat önellenőrzése (titkot nem ír ki)
    python -m app.cli report [--days 7]  # diagnosztikai jelentés: hibák, visszajelzések, használat
    python -m app.cli backup [--dest /data/backups] [--keep 14]  # konzisztens SQLite-mentés, rotálva
"""

from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy import func, select

from app.auth import check_password_strength, create_user, hash_password
from app.config import get_settings
from app.db import init_engine, session_factory
from app.models import AppUser
from app.services.retention import purge_expired


def _password(username: str = "") -> str:
    pw = getpass.getpass("Jelszó: ")
    if pw != getpass.getpass("Jelszó újra: "):
        sys.exit("A két jelszó nem egyezik.")
    try:
        check_password_strength(pw, username)
    except ValueError as exc:
        sys.exit(f"{exc}.")
    return pw


async def zello_check(settings) -> int:  # type: ignore[no-untyped-def]
    """Végigpróbálja a Zello-kapcsolatot; a jelszót, kulcsot, sid-et nem írja ki."""
    import time

    from app.zello.errors import ZelloError, ZelloHistoryUnavailable
    from app.zello.factory import create_zello_client

    ok = True

    def line(mark: str, text: str) -> None:
        print(f"  {mark} {text}")

    print(f"Zello önellenőrzés – hálózat: {settings.zello_network or '(MOCK)'}, felhasználó: {settings.zello_username}")
    if settings.mock_mode:
        print("  MOCK_MODE=true – a valós kapcsolatot nem ellenőrzi. Állítsd MOCK_MODE=false-ra.")
        return 1
    client = create_zello_client(settings)
    try:
        try:
            users = await client.list_users()
            line("✅", f"Bejelentkezés sikeres, {len(users)} felhasználó a hálózaton")
        except ZelloError as exc:
            line("❌", f"Bejelentkezés / felhasználólista: {exc}")
            return 1
        try:
            chans = await client.list_channels()
            line("✅", f"Csatornák ({len(chans)}): {', '.join(chans) or '–'}")
            ch = settings.zello_dispatch_channel
            if ch:
                line("✅" if ch in chans else "⚠️",
                     f"Irányítási csatorna „{ch}” " + ("létezik" if ch in chans else "NEM található a listában"))
            else:
                line("ℹ️", "ZELLO_DISPATCH_CHANNEL nincs megadva (a felületen bevetésenként választható)")
        except ZelloError as exc:
            ok = False
            line("❌", f"Csatornalista: {exc}")
        try:
            locs = await client.get_locations()
            fresh = [x for x in locs if time.time() - x.last_report < 1800]
            line("✅" if locs else "⚠️", f"Helyadat: {len(locs)} felhasználónak van pozíciója, "
                 f"ebből {len(fresh)} friss (30 percen belüli)"
                 + ("" if locs else " – be van kapcsolva a helykövetés, és megvan a „Mindig” engedély?"))
        except ZelloError as exc:
            ok = False
            line("❌", f"Helyadat: {exc}")
        name = next((u.username for u in users if u.username != settings.zello_username), None)
        if name:
            try:
                h = await client.get_user_history(name, int(time.time()) - 86400, int(time.time()))
                line("✅", f"Helyelőzmény (Premium Maps) elérhető ({name}: {len(h)} pont az elmúlt napban)")
            except ZelloHistoryUnavailable:
                line("ℹ️", "Helyelőzmény nem elérhető – a nyomvonal a 30 mp-es lekérdezésekből épül")
            except ZelloError as exc:
                line("ℹ️", f"Helyelőzmény: {exc}")
        try:
            msgs = await client.get_message_history(int(time.time()) - 86400, int(time.time()))
            tr = sum(1 for m in msgs if m.transcription)
            line("✅", f"Üzenet-előzmény (Message Vault) elérhető: {len(msgs)} üzenet az elmúlt napban, "
                 f"{tr} átirattal")
        except ZelloError as exc:
            line("ℹ️", f"Üzenet-előzmény nem elérhető ({exc.code}) – a Rádiónaplóhoz Message Vault kell")
    finally:
        await client.close()
    print("Kész." if ok else "Kész – hibákkal, lásd fent.")
    return 0 if ok else 1


BACKUP_PREFIX = "zello_sar-"


def backup_sqlite(database_url: str, dest: str, keep: int = 14) -> str:
    """Az SQLite online backup API-jával konzisztens másolat (WAL mellett is), integritás-ellenőrzéssel.
    A mentés csak a tulajdonosnak olvasható (600), és csak a legutóbbi `keep` darab marad meg – így a
    megőrzési idő után törölt bevetések legfeljebb ennyi nap múlva a mentésekből is eltűnnek."""
    import os
    import sqlite3
    import time
    from pathlib import Path

    if not database_url.startswith("sqlite:///") or database_url.startswith("sqlite:///:memory:"):
        sys.exit("A mentés csak fájl alapú SQLite adatbázissal működik.")
    if keep < 1:
        sys.exit("A --keep legalább 1 legyen.")
    src_path = database_url.removeprefix("sqlite:///")
    if not Path(src_path).exists():
        sys.exit(f"Nincs adatbázis: {src_path}")
    out_dir = Path(dest)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    target = out_dir / f"{BACKUP_PREFIX}{time.strftime('%Y%m%d-%H%M%S')}.db"
    tmp = target.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.close(fd)
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
        src.close()
    if ok != "ok":
        tmp.unlink(missing_ok=True)
        sys.exit(f"A mentés integritás-ellenőrzése hibás: {ok}")
    tmp.replace(target)
    for old in sorted(out_dir.glob(f"{BACKUP_PREFIX}*.db"))[:-keep]:
        old.unlink()
    return str(target)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add-user")
    a.add_argument("username")
    a.add_argument("--admin", action="store_true")
    a.add_argument("--generate", action="store_true", help="erős jelszó generálása és kiírása (tesztelőknek)")
    sub.add_parser("passwd").add_argument("username")
    sub.add_parser("delete-user").add_argument("username")
    sub.add_parser("list-users")
    sa = sub.add_parser("set-admin", help="adminjog megadása/elvétele")
    sa.add_argument("username")
    g = sa.add_mutually_exclusive_group(required=True)
    g.add_argument("--on", dest="admin", action="store_true")
    g.add_argument("--off", dest="admin", action="store_false")
    sub.add_parser("purge")
    sub.add_parser("zello-check")
    r = sub.add_parser("report")
    r.add_argument("--days", type=int, default=7)
    b = sub.add_parser("backup", help="konzisztens SQLite-mentés (futó app mellett is), a régieket törli")
    b.add_argument("--dest", default="/data/backups")
    b.add_argument("--keep", type=int, default=14, help="ennyi legutóbbi mentés marad meg")
    args = ap.parse_args(argv)

    settings = get_settings()
    if args.cmd == "backup":
        print(backup_sqlite(settings.database_url, args.dest, args.keep))
        return
    if args.cmd == "zello-check":
        import asyncio

        sys.exit(asyncio.run(zello_check(settings)))
    init_engine(settings.database_url)
    if args.cmd == "report":
        from app.services.report import build_report

        with session_factory()() as db:
            print(build_report(db, settings.log_dir, args.days))
        return
    with session_factory()() as db:
        if args.cmd == "add-user":
            if db.scalar(select(AppUser).where(AppUser.username == args.username)):
                sys.exit("Ilyen felhasználó már van.")
            if args.generate:
                from app.auth import generate_temp_password

                pw = generate_temp_password()
                create_user(db, args.username, pw, is_admin=args.admin, must_change=True)
                print(f"Létrehozva: {args.username}   ideiglenes jelszó: {pw}  (első belépéskor le kell cserélni)")
            else:
                create_user(db, args.username, _password(args.username), is_admin=args.admin)
                print(f"Létrehozva: {args.username}")
        elif args.cmd == "passwd":
            u = db.scalar(select(AppUser).where(AppUser.username == args.username))
            if u is None:
                sys.exit("Nincs ilyen felhasználó.")
            u.password_hash = hash_password(_password(args.username))
            u.must_change_password = False
            u.disabled = False
            db.commit()
            print("Jelszó módosítva.")
        elif args.cmd == "delete-user":
            u = db.scalar(select(AppUser).where(AppUser.username == args.username))
            if u is None:
                sys.exit("Nincs ilyen felhasználó.")
            if u.is_admin and db.scalar(
                    select(func.count()).select_from(AppUser).where(AppUser.is_admin.is_(True))) <= 1:
                sys.exit("Ő az utolsó admin – előbb adj adminjogot valaki másnak (set-admin).")
            db.delete(u)
            db.commit()
            print("Törölve.")
        elif args.cmd == "list-users":
            for u in db.scalars(select(AppUser).order_by(AppUser.username)):
                print(f"{u.username}{'  (admin)' if u.is_admin else '  (irányító)'}")
        elif args.cmd == "set-admin":
            u = db.scalar(select(AppUser).where(AppUser.username == args.username))
            if u is None:
                sys.exit("Nincs ilyen felhasználó.")
            if not args.admin and u.is_admin and db.scalar(
                    select(func.count()).select_from(AppUser).where(AppUser.is_admin.is_(True))) <= 1:
                sys.exit("Ő az utolsó admin – előbb adj adminjogot valaki másnak.")
            u.is_admin = args.admin
            db.commit()
            print(f"{u.username}: {'admin' if u.is_admin else 'irányító (nem admin)'}")
        elif args.cmd == "purge":
            n = purge_expired(db, settings.retention_days, audio_dir=settings.audio_dir)
            print(f"{n} lejárt bevetés törölve.")


if __name__ == "__main__":
    main()

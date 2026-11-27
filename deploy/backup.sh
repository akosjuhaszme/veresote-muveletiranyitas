#!/usr/bin/env bash
# VeresÖTE Műveletirányítás – napi SQLite-mentés a szerveren (a host oldalon fut, nem a konténerben).
#
#   cd ~/veresote-muveletiranyitas && bash deploy/backup.sh     # az éles compose projekttel (alapból a mappa neve)
#
# Mit csinál:
#   1. a futó app konténerben konzisztens mentést készít (python -m app.cli backup, SQLite online backup API,
#      integritás-ellenőrzéssel) a volume-on belül: /data/backups (ott az utolsó KEEP darab marad);
#   2. a legfrissebbet kimásolja a hostra: $BACKUP_DIR (700-as mappa, 600-as fájlok), gzip-pel;
#   3. ha meg van adva BACKUP_AGE_RECIPIENT (age nyilvános kulcs), titkosítja – CSAK titkosított mentés
#      mehet szerveren kívüli tárhelyre, mert helyadatot és neveket tartalmaz;
#   4. a hoston is csak az utolsó KEEP napnyi mentés marad (GDPR: a törölt bevetések ennyi idő múlva
#      a mentésekből is eltűnnek – a tájékoztatóban szereplő megőrzési idővel összhangban kell lennie).
#
# Ütemezés (cron): szerverszintű beállítás, például:
#   15 3 * * *  cd /home/ubuntu/veresote-muveletiranyitas && bash deploy/backup.sh >> /home/ubuntu/muveletiranyitas-backup.log 2>&1
set -euo pipefail
umask 077

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
PROJECT="${PROJECT:-veresote-muveletiranyitas}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/zsar-backups}"
KEEP="${KEEP:-14}"
BACKUP_AGE_RECIPIENT="${BACKUP_AGE_RECIPIENT:-}"

dc() { docker compose -f "$COMPOSE_FILE" -p "$PROJECT" "$@"; }

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

inner="$(dc exec -T app python -m app.cli backup --dest /data/backups --keep "$KEEP" | tail -n 1)"
case "$inner" in
  /data/backups/zello_sar-*.db) ;;
  *) echo "Hiba: váratlan mentési kimenet: $inner" >&2; exit 1 ;;
esac
name="$(basename "$inner")"
cid="$(dc ps -q app)"
docker cp "$cid:$inner" "$BACKUP_DIR/$name"
gzip -f "$BACKUP_DIR/$name"
out="$BACKUP_DIR/$name.gz"

if [ -n "$BACKUP_AGE_RECIPIENT" ]; then
  command -v age >/dev/null || { echo "Hiba: az 'age' nincs telepítve a szerveren" >&2; exit 1; }
  age -r "$BACKUP_AGE_RECIPIENT" -o "$out.age" "$out"
  rm -f "$out"
  out="$out.age"
fi
chmod 600 "$out"

# rotáció a hoston (a legutóbbi KEEP darab marad)
ls -1t "$BACKUP_DIR"/zello_sar-*.db.gz* 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f

echo "$(date -Is) mentés kész: $out ($(du -h "$out" | cut -f1))"

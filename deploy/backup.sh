#!/usr/bin/env bash
# Nightly backup of everything in /data (accounts, chats, uploaded datasets).
#
# Why not just copy the files? A SQLite file copied while the app writes to it can be
# torn. Python's sqlite3 backup API takes a consistent snapshot of each .db instead;
# every other file is copied as is. The result is one .tar.gz on the host.
#
# Run from the repo folder, or from cron:
#   15 3 * * *  cd /home/ubuntu/querent && ./deploy/backup.sh >> backups/backup.log 2>&1
set -euo pipefail

cd "$(dirname "$0")/.."
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p backups
out="backups/querent-$(date +%Y%m%d-%H%M%S).tar.gz"

docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T backend python - > "$out.part" <<'PY'
import pathlib, sqlite3, sys, tarfile, tempfile

root = pathlib.Path("/data")
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as tar, tempfile.TemporaryDirectory() as tmp:
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        name = str(path.relative_to(root))
        if path.suffix == ".db":
            snap = pathlib.Path(tmp) / "snap.db"
            src, dst = sqlite3.connect(path), sqlite3.connect(snap)
            src.backup(dst)
            src.close(); dst.close()
            tar.add(snap, arcname=name)
            snap.unlink()
        elif not path.name.endswith(("-wal", "-shm", "-journal")):
            tar.add(path, arcname=name)
PY
mv "$out.part" "$out"
echo "$(date -Is) wrote $out ($(du -h "$out" | cut -f1))"

find backups -name 'querent-*.tar.gz' -mtime +"$KEEP_DAYS" -delete

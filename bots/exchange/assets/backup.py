"""Private, consistent data backups. Never export bot tokens to Telegram."""
import json, os, sqlite3, tempfile, time, zipfile, secrets
from datetime import datetime, timezone
from pathlib import Path

TEMPLATES=('dashboard-template.jpg','crypto-luxury-template.jpg','iran-luxury-template.jpg')
SEND_LIMIT=49_000_000
KEEP=10

def prepare_assets(data):
    data=Path(data)
    assets=data/'assets'
    assets.mkdir(mode=0o700,parents=True,exist_ok=True)
    for name in TEMPLATES:
        old=data/name;new=assets/name
        # Preserve a previously installed custom file on upgrade.
        if old.is_file() and not old.is_symlink() and not new.exists():
            os.replace(old,new)
    return assets

def backup_files(data):
    root=Path(data)/'backups'
    if not root.is_dir():return []
    return sorted((p for p in root.glob('viper-exchange-*.zip') if p.is_file() and not p.is_symlink()),key=lambda p:p.name,reverse=True)

def create_backup(data):
    data=Path(data).resolve()
    root=data/'backups';root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.is_symlink():raise ValueError('invalid backup path')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    dest=root/('viper-exchange-'+stamp+'-'+secrets.token_hex(4)+'.zip')
    start=time.monotonic()
    with tempfile.TemporaryDirectory(prefix='.snapshot-',dir=root) as work:
        snapshot=Path(work)/'bot.sqlite3'
        source=sqlite3.connect((data/'bot.sqlite3').as_uri()+'?mode=ro',uri=True,timeout=5)
        target=sqlite3.connect(snapshot)
        try:
            def progress(status,remaining,total):
                if time.monotonic()-start>45:raise TimeoutError('snapshot timed out')
            source.backup(target,pages=128,progress=progress,sleep=.05)
            if target.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('invalid snapshot')
        finally:
            target.close();source.close()
        tmp=Path(work)/'archive.zip'
        members=['bot.sqlite3']
        with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            z.write(snapshot,'bot.sqlite3')
            # Only known runtime artwork; no arbitrary files, secrets, WAL or
            # nested backup archives. Include any legacy copy for safety.
            for parent in (data/'assets',data):
                if parent.is_symlink():continue
                for name in TEMPLATES:
                    path=parent/name
                    if path.is_file() and not path.is_symlink():
                        arc=path.relative_to(data).as_posix()
                        z.write(path,arc);members.append(arc)
            z.writestr('manifest.json',json.dumps({'format':1,'service':'viper-exchange','created_utc':datetime.now(timezone.utc).isoformat(),'files':members,'credentials_included':False},indent=2))
        os.chmod(tmp,0o600);os.replace(tmp,dest)
    for p in backup_files(data)[KEEP:]:
        try:p.unlink()
        except OSError:pass
    return dest

"""Consistent SQLite snapshot; run as the Viper Mail service user on encrypted storage."""
import argparse,os,sqlite3,tempfile,time
from pathlib import Path
def backup(source,destination):
    os.umask(0o077)
    source=Path(source).resolve()
    directory=Path(destination).resolve()
    if not source.is_file(): raise ValueError("Database missing")
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    if directory.stat().st_mode & 0o077: raise ValueError("Backup directory must be private")
    fd,name=tempfile.mkstemp(prefix=".viper-",suffix=".sqlite3",dir=directory);os.close(fd)
    path=Path(name)
    try:
        with sqlite3.connect(source.as_uri()+"?mode=ro",uri=True) as src,sqlite3.connect(path) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok": raise RuntimeError("Backup verification failed")
        target=directory/("mail-"+str(time.time_ns())+".sqlite3")
        os.replace(path,target)
        return target
    finally:
        path.unlink(missing_ok=True)
def main():
    p=argparse.ArgumentParser();p.add_argument("destination");a=p.parse_args()
    print(backup(os.environ["DB_PATH"],a.destination))
if __name__=="__main__": main()

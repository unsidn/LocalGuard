import sqlite3

def connect(path):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS events(time TEXT, action TEXT, name TEXT, kind TEXT, device TEXT)")
    db.executescript("""
            CREATE TABLE IF NOT EXISTS preferences(name TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE IF NOT EXISTS trusted(device TEXT PRIMARY KEY,name TEXT,added TEXT);
            CREATE TABLE IF NOT EXISTS appearance(id INTEGER PRIMARY KEY,dark INTEGER,accent TEXT);
            CREATE TABLE IF NOT EXISTS rules(device TEXT PRIMARY KEY,name TEXT,mode TEXT,expires INTEGER);
            CREATE TABLE IF NOT EXISTS audit(time TEXT,action TEXT,name TEXT,device TEXT);
            CREATE TABLE IF NOT EXISTS disk_policy(device TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE IF NOT EXISTS file_events(time TEXT,action TEXT,path TEXT,destination TEXT,
                root TEXT,volume TEXT,serial TEXT,detail TEXT);
            CREATE INDEX IF NOT EXISTS file_events_time ON file_events(time);
            CREATE INDEX IF NOT EXISTS events_time ON events(time);
        """)
    return db

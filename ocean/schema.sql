PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
PRAGMA synchronous=FULL;
CREATE TABLE IF NOT EXISTS prompts(
 version INTEGER PRIMARY KEY, body TEXT NOT NULL, reason TEXT, actor TEXT, created TEXT, restored_from INTEGER, refs TEXT);
CREATE TABLE IF NOT EXISTS heads(
 id INTEGER PRIMARY KEY, parent INTEGER REFERENCES heads, cycle INTEGER UNIQUE, prompt INTEGER REFERENCES prompts, summary TEXT, created TEXT, action TEXT);
CREATE TABLE IF NOT EXISTS visible(id INTEGER PRIMARY KEY REFERENCES heads);
CREATE TABLE IF NOT EXISTS runtime(
 individual TEXT PRIMARY KEY, head INTEGER REFERENCES heads, desired TEXT, started TEXT, uptime REAL, last TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS cycles(
 id INTEGER PRIMARY KEY, base INTEGER, started TEXT, ended TEXT, model TEXT, outcome TEXT, attempt INTEGER, duration REAL);
CREATE TABLE IF NOT EXISTS events(
 seq INTEGER PRIMARY KEY, cycle INTEGER, attempt INTEGER, time TEXT, kind TEXT, payload TEXT);
CREATE INDEX IF NOT EXISTS trace ON events(cycle,seq);
CREATE TRIGGER IF NOT EXISTS immutable_events BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TRIGGER IF NOT EXISTS keep_events BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TABLE IF NOT EXISTS inbox(
 seq INTEGER PRIMARY KEY, id TEXT UNIQUE, sender TEXT, name TEXT, type TEXT, content TEXT, received TEXT, idem TEXT, processed INTEGER, UNIQUE(sender,idem));
CREATE INDEX IF NOT EXISTS inbox_cycle_sender ON inbox(processed,sender);
CREATE TABLE IF NOT EXISTS outbox(
 id TEXT PRIMARY KEY, recipient TEXT, reply_to TEXT REFERENCES inbox(id), content TEXT, created TEXT, cycle INTEGER);
CREATE TABLE IF NOT EXISTS memories(
 id TEXT PRIMARY KEY, head INTEGER REFERENCES heads, text TEXT, type TEXT, source TEXT, created TEXT, refs TEXT, scope TEXT, corrects TEXT);
CREATE INDEX IF NOT EXISTS recent ON memories(scope,created);
CREATE INDEX IF NOT EXISTS corrections ON memories(corrects);
CREATE TABLE IF NOT EXISTS vectors(
 id TEXT REFERENCES memories, model TEXT, vec BLOB, PRIMARY KEY(id,model));
CREATE TABLE IF NOT EXISTS recalls(
 id TEXT PRIMARY KEY, cycle INTEGER, query TEXT, results TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS wiki(
 revision TEXT PRIMARY KEY, page_id TEXT, title TEXT, markdown TEXT, head INTEGER REFERENCES heads, created TEXT, refs TEXT, redirect_to TEXT, previous TEXT, UNIQUE(head,page_id));
CREATE INDEX IF NOT EXISTS pages ON wiki(page_id,head);
CREATE TABLE IF NOT EXISTS restores(
 idem TEXT PRIMARY KEY, request TEXT, result TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS usage(
 id TEXT PRIMARY KEY, cycle INTEGER, attempt INTEGER, kind TEXT, provider TEXT, created TEXT, state TEXT, amount REAL, input INTEGER, output INTEGER);
CREATE INDEX IF NOT EXISTS usage_time ON usage(created);
PRAGMA user_version=1;

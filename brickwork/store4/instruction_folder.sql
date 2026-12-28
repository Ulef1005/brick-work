-- Instruction folder, schema 4.16 (#1458): the PDFs found in the mounted instruction folder, by their path in it. The same statements the 4.15 to 4.16 upgrade runs.
-- A linked file names its instruction_file row in file_id; the real file is found only through this table. ignored_at: set aside by the user; missing_at: not found by the last complete scan.
CREATE TABLE instruction_folder_file(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 path TEXT NOT NULL UNIQUE CHECK('/'||path||'/' NOT LIKE '%//%' AND '/'||path||'/' NOT LIKE '%/./%' AND '/'||path||'/' NOT LIKE '%/../%'),  -- relative to the folder: no empty, `.` or `..` part
 size INTEGER NOT NULL CHECK(size>=0),
 mtime_ns INTEGER NOT NULL,
 file_id INTEGER UNIQUE REFERENCES instruction_file(id),
 ignored_at TEXT, missing_at TEXT) STRICT;

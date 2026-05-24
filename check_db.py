import sqlite3
import os

db_path = os.path.join(os.environ['APPDATA'], '课程定时精灵', 'data', 'assistant.db')
print('数据库路径:', db_path)
print('文件存在:', os.path.exists(db_path))
print()

conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

# 检查所有表
tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
print('=== 数据库中的表 ===')
for t in tables:
    print(f'  {t["name"]}')
print()

# 检查课程表
print('=== 所有课程数据 ===')

# 先检查表结构
schema = conn.execute('PRAGMA table_info(courses)').fetchall()
print('课程表结构:')
for col in schema:
    print(f'  {col["name"]} ({col["type"]})')
print()

courses = conn.execute('SELECT * FROM courses').fetchall()
print(f'共 {len(courses)} 条课程记录')
for c in courses:
    print(dict(c))
print()

# 检查设置表
print('=== 所有设置数据 ===')
settings = conn.execute('SELECT * FROM settings').fetchall()
print(f'共 {len(settings)} 条设置记录')
for s in settings:
    print(f'  {s["key"]} = {s["value"]}')
print()

# 检查schedule_changes表
print('=== 调课/补课记录 ===')
schema2 = conn.execute('PRAGMA table_info(schedule_changes)').fetchall()
print('schedule_changes表结构:')
for col in schema2:
    print(f'  {col["name"]} ({col["type"]})')
print()

changes = conn.execute('SELECT * FROM schedule_changes').fetchall()
print(f'共 {len(changes)} 条记录')
for c in changes:
    print(dict(c))
print()

# 检查notes表
print('=== 记事数据 ===')
notes = conn.execute('SELECT * FROM notes').fetchall()
print(f'共 {len(notes)} 条记录')
for n in notes:
    print(dict(n))

conn.close()

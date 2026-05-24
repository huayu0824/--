"""
数据库层 - SQLite 操作
"""
import sqlite3, os, json, csv, io
from datetime import datetime


def _get_data_dir():
    """获取 %APPDATA%/课程定时精灵/data 路径，确保数据持久化"""
    app_data = os.environ.get('APPDATA', os.path.expanduser('~'))
    data_dir = os.path.join(app_data, '课程定时精灵', 'data')
    os.makedirs(data_dir, exist_ok=True)
    return data_dir


class Database:
    def __init__(self, db_path=None):
        if db_path is None:
            db_path = os.path.join(_get_data_dir(), "assistant.db")
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_tables()

    def _cur(self):
        """获取新游标"""
        return self.conn.cursor()

    def _update_fields(self, table: str, id_col: str, id_val, data: dict, allowed_keys: list):
        """通用更新方法：动态构建 SET 子句"""
        fields, values = [], []
        for k in allowed_keys:
            if k in data:
                fields.append(f"{k}=?")
                values.append(data[k])
        if fields:
            cur = self._cur()
            fields.append("updated_at=datetime('now','localtime')")
            values.append(id_val)
            cur.execute(f"UPDATE {table} SET {', '.join(fields)} WHERE {id_col}=?", values)
            self.conn.commit()

    def _init_tables(self):
        cur = self._cur()

        # ---- courses 表 ----
        cur.execute("""CREATE TABLE IF NOT EXISTS courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, weekday INTEGER NOT NULL,
            start_time TEXT NOT NULL, end_time TEXT NOT NULL,
            location TEXT DEFAULT '', teacher TEXT DEFAULT '',
            color TEXT DEFAULT '#4A90D9',
            remind_before_start INTEGER DEFAULT 5,
            remind_before_end INTEGER DEFAULT 5,
            is_active INTEGER DEFAULT 1,
            week_type INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now','localtime')),
            updated_at TEXT DEFAULT (datetime('now','localtime'))
        )""")
        # 兼容旧版：添加 week_type 字段
        cur.execute("PRAGMA table_info(courses)")
        if 'week_type' not in {r[1] for r in cur.fetchall()}:
            cur.execute("ALTER TABLE courses ADD COLUMN week_type INTEGER DEFAULT 0")

        # ---- schedule_changes 表 ----
        cur.execute("""CREATE TABLE IF NOT EXISTS schedule_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL,
            original_weekday INTEGER DEFAULT NULL, original_date TEXT DEFAULT '',
            new_weekday INTEGER NOT NULL, new_date TEXT DEFAULT '',
            new_start_time TEXT NOT NULL, new_end_time TEXT NOT NULL,
            change_type TEXT DEFAULT 'adjust',
            is_permanent INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1,
            note TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )""")
        cur.execute("PRAGMA table_info(schedule_changes)")
        if 'note' not in {r[1] for r in cur.fetchall()}:
            cur.execute("ALTER TABLE schedule_changes ADD COLUMN note TEXT DEFAULT ''")

        # ---- reminders 表 ----
        cur.execute("""CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL, content TEXT DEFAULT '',
            reminder_date TEXT DEFAULT '', reminder_time TEXT DEFAULT '',
            reminder_type TEXT DEFAULT '一般', reminder_method TEXT DEFAULT '弹窗',
            task TEXT DEFAULT '', music TEXT DEFAULT '',
            app_path TEXT DEFAULT '', web_url TEXT DEFAULT '',
            repeat_mode TEXT DEFAULT '一次性', is_active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT (datetime('now','localtime')),
            updated_at TEXT DEFAULT (datetime('now','localtime'))
        )""")

        # ---- notes 表 ----
        # 检测旧版结构并迁移
        cur.execute("PRAGMA table_info(notes)")
        existing = {r[1] for r in cur.fetchall()}
        if existing and 'category' in existing and 'date' not in existing:
            cur.execute("ALTER TABLE notes RENAME TO notes_old")
            cur.execute("""CREATE TABLE notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL, type TEXT DEFAULT '备忘',
                title TEXT NOT NULL, content TEXT DEFAULT '',
                is_completed INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now','localtime')),
                updated_at TEXT DEFAULT (datetime('now','localtime'))
            )""")
            try:
                cur.execute("""INSERT INTO notes (title, content, is_completed, created_at, updated_at, date, type)
                    SELECT title, content, is_completed, created_at, updated_at,
                           date(created_at), CASE WHEN is_todo=1 THEN '待办' ELSE '备忘' END
                    FROM notes_old""")
            except:
                pass
            cur.execute("DROP TABLE IF EXISTS notes_old")
        else:
            cur.execute("""CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL, type TEXT DEFAULT '备忘',
                title TEXT NOT NULL, content TEXT DEFAULT '',
                is_completed INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now','localtime')),
                updated_at TEXT DEFAULT (datetime('now','localtime'))
            )""")

        # ---- settings 表 ----
        cur.execute("""CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT DEFAULT ''
        )""")
        cur.execute("SELECT COUNT(*) FROM settings")
        if cur.fetchone()[0] == 0:
            defaults = {
                'auto_start': '0', 'minimize_to_tray': '1', 'notification_sound': '1',
                'theme': 'light', 'default_remind_before_start': '5', 'default_remind_before_end': '5',
                'countdown_position': 'top-right', 'countdown_mode': 'always',
                'countdown_enabled': '1', 'backup_enabled': '0', 'backup_interval': '7',
                'last_backup': '', 'countdown_duration': '8', 'sunday_first': '0',
                'semester_start': '2026-02-23',
            }
            for k, v in defaults.items():
                cur.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (k, v))

        self.conn.commit()

    # ========== 课程 CRUD ==========
    def add_course(self, data):
        cur = self._cur()
        cur.execute("""INSERT INTO courses
            (name, weekday, start_time, end_time, location, teacher, color,
             remind_before_start, remind_before_end, is_active, week_type)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (
            data['name'], data['weekday'], data['start_time'], data['end_time'],
            data.get('location', ''), data.get('teacher', ''), data.get('color', '#4A90D9'),
            data.get('remind_before_start', 5), data.get('remind_before_end', 5),
            data.get('is_active', 1), data.get('week_type', 0)))
        self.conn.commit()
        return cur.lastrowid

    def get_all_courses(self):
        cur = self._cur()
        cur.execute("SELECT * FROM courses ORDER BY weekday, start_time")
        return [dict(r) for r in cur.fetchall()]

    def get_courses_by_weekday(self, weekday):
        cur = self._cur()
        cur.execute("SELECT * FROM courses WHERE weekday=? AND is_active=1 ORDER BY start_time", (weekday,))
        return [dict(r) for r in cur.fetchall()]

    def get_active_courses(self):
        cur = self._cur()
        cur.execute("SELECT * FROM courses WHERE is_active=1 ORDER BY weekday, start_time")
        return [dict(r) for r in cur.fetchall()]

    def get_course_by_id(self, cid):
        cur = self._cur()
        cur.execute("SELECT * FROM courses WHERE id=?", (cid,))
        r = cur.fetchone()
        return dict(r) if r else None

    def update_course(self, cid, data):
        self._update_fields('courses', 'id', cid, data, [
            'name', 'weekday', 'start_time', 'end_time', 'location', 'teacher',
            'color', 'remind_before_start', 'remind_before_end', 'is_active', 'week_type'
        ])

    def delete_course(self, cid):
        cur = self._cur()
        cur.execute("DELETE FROM courses WHERE id=?", (cid,))
        self.conn.commit()

    def get_course_count(self):
        cur = self._cur()
        cur.execute("SELECT COUNT(*) FROM courses")
        return cur.fetchone()[0]

    # ========== 课程 CSV 导入导出 ==========
    
    # 星期名称映射（中文 -> 数字，周一=0，周日=6）
    WEEKDAY_CN_MAP = {
        '周一': 0, '周二': 1, '周三': 2, '周四': 3, '周五': 4, '周六': 5, '周日': 6,
        '星期一': 0, '星期二': 1, '星期三': 2, '星期四': 3, '星期五': 4, '星期六': 5, '星期日': 6,
        '星期1': 0, '星期2': 1, '星期3': 2, '星期4': 3, '星期5': 4, '星期6': 5, '星期7': 6,
    }
    
    # 颜色预设列表（用于导入时自动分配颜色）
    COURSE_COLORS = [
        '#4A90D9', '#5CB85C', '#F0AD4E', '#D9534F',
        '#8E44AD', '#1ABC9C', '#E67E22', '#3498DB',
        '#E74C3C', '#2ECC71', '#F39C12', '#9B59B6'
    ]

    def _parse_weekday(self, val):
        """将 weekday 值解析为数字（0=周一，6=周日）
        支持：中文（周一~周日）、数字（0~6 或 1~7）
        """
        val = str(val).strip()
        # 尝试中文映射
        if val in self.WEEKDAY_CN_MAP:
            return self.WEEKDAY_CN_MAP[val]
        # 尝试数字解析
        try:
            num = int(val)
            if 1 <= num <= 7:
                return num - 1  # 1~7 -> 0~6
            if 0 <= num <= 6:
                return num  # 0~6 直接返回
        except ValueError:
            pass
        raise ValueError(f"无法识别的星期值: '{val}'，请使用 周一~周日、0~6 或 1~7")

    def get_csv_template_path(self):
        """获取 CSV 模板文件路径（位于 data 目录下）"""
        return os.path.join(_get_data_dir(), "课程导入模板.csv")

    def generate_csv_template(self):
        """生成 CSV 导入模板文件，返回文件路径"""
        filepath = self.get_csv_template_path()
        with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerow(['name', 'weekday', 'start_time', 'end_time', 'location', 
                             'week_type', 'remind_before_start', 'remind_before_end', 'color'])
            writer.writerow(['高等数学', '周一', '08:00', '09:40', '教学楼301', '0', '5', '5', '#4A90D9'])
            writer.writerow(['大学英语', '周三', '10:00', '11:40', '外语楼205', '0', '5', '5', '#5CB85C'])
            writer.writerow(['体育', '周五', '14:00', '15:40', '体育馆', '1', '5', '5', '#F0AD4E'])
        return filepath

    def export_courses_csv(self, filepath):
        """将所有课程导出为 CSV 文件
        返回: 导出的课程数量
        """
        courses = self.get_all_courses()
        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
        
        with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            # 写表头
            writer.writerow(['name', 'weekday', 'start_time', 'end_time', 'location',
                             'week_type', 'remind_before_start', 'remind_before_end', 'color'])
            # 写数据
            for c in courses:
                writer.writerow([
                    c['name'],
                    weekday_names[c['weekday']],
                    c['start_time'],
                    c['end_time'],
                    c.get('location', ''),
                    c.get('week_type', 0),
                    c.get('remind_before_start', 5),
                    c.get('remind_before_end', 5),
                    c.get('color', '#4A90D9'),
                ])
        return len(courses)

    def import_courses_csv(self, filepath):
        """从 CSV 文件导入课程
        返回: (成功数, 失败数, 错误列表)
        """
        success = 0
        failed = 0
        errors = []
        color_index = 0
        
        # 检测文件编码（优先 utf-8-sig / utf-8 / gbk）
        detected_encoding = 'utf-8-sig'
        try:
            with open(filepath, 'rb') as f:
                raw = f.read(4)
            if raw[:3] == b'\xef\xbb\xbf':
                detected_encoding = 'utf-8-sig'
            elif raw[:2] == b'\xff\xfe':
                detected_encoding = 'utf-16-le'
            elif raw[:2] == b'\xfe\xff':
                detected_encoding = 'utf-16-be'
            else:
                # 尝试 utf-8，失败则用 gbk
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        f.read(100)
                    detected_encoding = 'utf-8'
                except UnicodeDecodeError:
                    detected_encoding = 'gbk'
        except Exception:
            detected_encoding = 'utf-8'
        
        # 获取现有课程数量用于颜色轮询
        existing_count = self.get_course_count()
        color_index = existing_count % len(self.COURSE_COLORS)

        with open(filepath, 'r', encoding=detected_encoding) as f:
            # 跳过 BOM（Python 3 的 utf-8-sig 会自动处理，但其他编码不会）
            content = f.read()
            if content.startswith('\ufeff'):
                content = content[1:]
            reader = csv.DictReader(io.StringIO(content))
            
            # 验证必要列
            required_cols = ['name', 'weekday', 'start_time', 'end_time']
            if reader.fieldnames:
                missing = [c for c in required_cols if c not in reader.fieldnames]
                if missing:
                    raise ValueError(f"CSV 文件缺少必要列: {', '.join(missing)}。"
                                     f"必需列: name, weekday, start_time, end_time")
            
            for row_num, row in enumerate(reader, start=2):  # 从第2行开始（第1行是表头）
                try:
                    name = row.get('name', '').strip()
                    if not name:
                        failed += 1
                        errors.append(f"第{row_num}行: 课程名称为空")
                        continue
                    
                    # 解析 weekday
                    weekday_raw = row.get('weekday', '').strip()
                    if not weekday_raw:
                        failed += 1
                        errors.append(f"第{row_num}行（{name}）: 星期为空")
                        continue
                    try:
                        weekday = self._parse_weekday(weekday_raw)
                    except ValueError as e:
                        failed += 1
                        errors.append(f"第{row_num}行（{name}）: {e}")
                        continue
                    
                    # 解析时间
                    start_time = row.get('start_time', '').strip()
                    end_time = row.get('end_time', '').strip()
                    if not start_time or not end_time:
                        failed += 1
                        errors.append(f"第{row_num}行（{name}）: 上课时间或下课时间为空")
                        continue
                    try:
                        datetime.strptime(start_time, '%H:%M')
                        datetime.strptime(end_time, '%H:%M')
                    except ValueError:
                        failed += 1
                        errors.append(f"第{row_num}行（{name}）: 时间格式错误，请使用 HH:MM 格式（如 08:00）")
                        continue
                    
                    # 解析 week_type
                    week_type_raw = row.get('week_type', '').strip()
                    if week_type_raw:
                        try:
                            week_type = int(week_type_raw)
                            if week_type not in (0, 1, 2):
                                week_type = 0
                        except ValueError:
                            week_type = 0
                    else:
                        week_type = 0
                    
                    # 解析提醒时间
                    remind_start = row.get('remind_before_start', '').strip()
                    try:
                        remind_before_start = int(remind_start) if remind_start else 5
                    except ValueError:
                        remind_before_start = 5
                    
                    remind_end = row.get('remind_before_end', '').strip()
                    try:
                        remind_before_end = int(remind_end) if remind_end else 5
                    except ValueError:
                        remind_before_end = 5
                    
                    # 颜色：如果 CSV 中有指定且有效则使用，否则自动轮询
                    color_raw = row.get('color', '').strip()
                    if color_raw and color_raw.startswith('#') and len(color_raw) == 7:
                        color = color_raw
                    else:
                        color = self.COURSE_COLORS[color_index % len(self.COURSE_COLORS)]
                        color_index += 1
                    
                    # 上课地点
                    location = row.get('location', '').strip()
                    
                    # 添加课程
                    self.add_course({
                        'name': name,
                        'weekday': weekday,
                        'start_time': start_time,
                        'end_time': end_time,
                        'location': location,
                        'color': color,
                        'remind_before_start': remind_before_start,
                        'remind_before_end': remind_before_end,
                        'week_type': week_type,
                    })
                    success += 1
                    
                except Exception as e:
                    failed += 1
                    errors.append(f"第{row_num}行: {str(e)}")
                    continue
        
        return success, failed, errors

    # ========== 调课/补课 CRUD ==========
    def add_schedule_change(self, data):
        cur = self._cur()
        cur.execute("""INSERT INTO schedule_changes
            (course_id, original_weekday, original_date, new_weekday, new_date,
             new_start_time, new_end_time, change_type, is_permanent, note)
            VALUES (?,?,?,?,?,?,?,?,?,?)""", (
            data['course_id'], data.get('original_weekday'), data.get('original_date', ''),
            data['new_weekday'], data.get('new_date', ''), data['new_start_time'],
            data['new_end_time'], data.get('change_type', 'adjust'),
            data.get('is_permanent', 0), data.get('note', '')))
        self.conn.commit()
        return cur.lastrowid

    def get_active_schedule_changes(self):
        cur = self._cur()
        cur.execute("""SELECT sc.*, c.name course_name, c.color course_color
            FROM schedule_changes sc LEFT JOIN courses c ON sc.course_id=c.id
            WHERE sc.is_active=1 ORDER BY sc.new_weekday, sc.new_start_time""")
        return [dict(r) for r in cur.fetchall()]

    def get_schedule_changes_for_date(self, date_str):
        cur = self._cur()
        cur.execute("""SELECT sc.*, c.name course_name, c.color course_color, c.week_type course_week_type
            FROM schedule_changes sc LEFT JOIN courses c ON sc.course_id=c.id
            WHERE sc.is_active=1 AND (sc.new_date=? OR
            (sc.change_type='adjust' AND sc.is_permanent=1))
            ORDER BY sc.new_start_time""", (date_str,))
        return [dict(r) for r in cur.fetchall()]

    def get_schedule_changes_for_course(self, course_id):
        cur = self._cur()
        cur.execute("""SELECT * FROM schedule_changes
            WHERE course_id=? AND is_active=1 ORDER BY created_at DESC""", (course_id,))
        return [dict(r) for r in cur.fetchall()]

    def get_schedule_changes_by_weekday(self, weekday):
        cur = self._cur()
        cur.execute("""SELECT sc.*, c.name course_name, c.color course_color
            FROM schedule_changes sc LEFT JOIN courses c ON sc.course_id=c.id
            WHERE sc.is_active=1 AND sc.new_weekday=? ORDER BY sc.new_start_time""", (weekday,))
        return [dict(r) for r in cur.fetchall()]

    def get_schedule_change_by_id(self, sc_id):
        cur = self._cur()
        cur.execute("""SELECT sc.*, c.name course_name, c.color course_color
            FROM schedule_changes sc LEFT JOIN courses c ON sc.course_id=c.id
            WHERE sc.id=?""", (sc_id,))
        r = cur.fetchone()
        return dict(r) if r else None

    def update_schedule_change(self, sc_id, data):
        self._update_fields('schedule_changes', 'id', sc_id, data, [
            'new_weekday', 'new_date', 'new_start_time', 'new_end_time',
            'is_permanent', 'is_active', 'note'
        ])

    def deactivate_schedule_change(self, sc_id):
        self.update_schedule_change(sc_id, {'is_active': 0})

    def delete_schedule_change(self, sc_id):
        cur = self._cur()
        cur.execute("DELETE FROM schedule_changes WHERE id=?", (sc_id,))
        self.conn.commit()

    # ========== 提醒 CRUD ==========
    def add_reminder(self, data):
        cur = self._cur()
        cur.execute("""INSERT INTO reminders
            (title, content, reminder_date, reminder_time, reminder_type,
             reminder_method, task, music, app_path, web_url, repeat_mode)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (
            data['title'], data.get('content', ''), data.get('date', ''),
            data.get('time', ''), data.get('type', '一般'), data.get('method', '弹窗'),
            data.get('task', ''), data.get('music', ''), data.get('app_path', ''),
            data.get('web_url', ''), data.get('repeat', '一次性')))
        self.conn.commit()
        return cur.lastrowid

    def get_all_reminders(self):
        cur = self._cur()
        cur.execute("SELECT * FROM reminders ORDER BY created_at DESC")
        return cur.fetchall()

    def get_active_reminders(self):
        cur = self._cur()
        cur.execute("SELECT * FROM reminders WHERE is_active=1 ORDER BY reminder_date, reminder_time")
        return cur.fetchall()

    def update_reminder(self, rid, data):
        self._update_fields('reminders', 'id', rid, data, [
            'title', 'content', 'reminder_date', 'reminder_time', 'reminder_type',
            'reminder_method', 'task', 'music', 'app_path', 'web_url', 'repeat_mode', 'is_active'
        ])

    def delete_reminder(self, rid):
        cur = self._cur()
        cur.execute("DELETE FROM reminders WHERE id=?", (rid,))
        self.conn.commit()

    # ========== 记事 CRUD ==========
    def add_note(self, data):
        cur = self._cur()
        cur.execute("""INSERT INTO notes (date, type, title, content, is_completed)
            VALUES (?,?,?,?,?)""", (
            data['date'], data.get('type', '备忘'), data['title'],
            data.get('content', ''), data.get('is_completed', 0)))
        self.conn.commit()
        return cur.lastrowid

    def get_all_notes(self):
        cur = self._cur()
        cur.execute("SELECT * FROM notes ORDER BY date DESC, id DESC")
        return [dict(r) for r in cur.fetchall()]

    def get_note_by_id(self, nid):
        cur = self._cur()
        cur.execute("SELECT * FROM notes WHERE id=?", (nid,))
        r = cur.fetchone()
        return dict(r) if r else None

    def get_notes_by_date(self, date_str):
        cur = self._cur()
        cur.execute("SELECT * FROM notes WHERE date=? ORDER BY id DESC", (date_str,))
        return [dict(r) for r in cur.fetchall()]

    def get_notes_by_type(self, note_type):
        cur = self._cur()
        cur.execute("SELECT * FROM notes WHERE type=? ORDER BY date DESC", (note_type,))
        return [dict(r) for r in cur.fetchall()]

    def get_notes_by_date_range(self, start_date, end_date):
        cur = self._cur()
        cur.execute("SELECT * FROM notes WHERE date BETWEEN ? AND ? ORDER BY date DESC, id DESC",
                     (start_date, end_date))
        return [dict(r) for r in cur.fetchall()]

    def update_note(self, nid, data):
        self._update_fields('notes', 'id', nid, data, [
            'date', 'type', 'title', 'content', 'is_completed'
        ])

    def delete_note(self, nid):
        cur = self._cur()
        cur.execute("DELETE FROM notes WHERE id=?", (nid,))
        self.conn.commit()

    def get_note_types(self):
        cur = self._cur()
        cur.execute("SELECT DISTINCT type FROM notes ORDER BY type")
        return [r[0] for r in cur.fetchall()]

    def get_note_count(self):
        cur = self._cur()
        cur.execute("SELECT COUNT(*) FROM notes")
        return cur.fetchone()[0]

    # ========== 设置操作 ==========
    def get_setting(self, key):
        cur = self._cur()
        cur.execute("SELECT value FROM settings WHERE key=?", (key,))
        r = cur.fetchone()
        return r[0] if r else ''

    def set_setting(self, key, value):
        cur = self._cur()
        cur.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))
        self.conn.commit()

    def get_all_settings(self):
        cur = self._cur()
        cur.execute("SELECT key, value FROM settings")
        return {r[0]: r[1] for r in cur.fetchall()}

    # ========== 数据导入导出 ==========
    def export_all_data(self):
        cur = self._cur()
        data = {}
        for table in ['courses', 'schedule_changes', 'reminders', 'notes', 'settings']:
            cur.execute(f"SELECT * FROM {table}")
            data[table] = [dict(r) for r in cur.fetchall()]
        return data

    def import_all_data(self, data):
        """全量导入数据（先清空后写入）"""
        cur = self._cur()
        table_columns = {
            'courses': ['name', 'weekday', 'start_time', 'end_time', 'location', 'teacher',
                        'color', 'remind_before_start', 'remind_before_end', 'is_active', 'week_type',
                        'created_at', 'updated_at'],
            'reminders': ['title', 'content', 'reminder_date', 'reminder_time', 'reminder_type',
                          'reminder_method', 'task', 'music', 'app_path', 'web_url', 'repeat_mode',
                          'is_active', 'created_at', 'updated_at'],
            'notes': ['date', 'type', 'title', 'content', 'is_completed', 'created_at', 'updated_at'],
            'schedule_changes': ['course_id', 'original_weekday', 'original_date', 'new_weekday',
                                 'new_date', 'new_start_time', 'new_end_time', 'change_type',
                                 'is_permanent', 'is_active', 'note', 'created_at'],
            'settings': ['key', 'value'],
        }
        for table, rows in data.items():
            if table not in table_columns or not rows:
                continue
            cur.execute(f"DELETE FROM {table}")
            cols = table_columns[table]
            placeholders = ','.join(['?'] * len(cols))
            sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders})"
            if table == 'settings':
                for r in rows:
                    cur.execute(sql, (r.get('key', r.get('key', '')), r.get('value', r.get('value', ''))))
            else:
                for r in rows:
                    cur.execute(sql, [r.get(c, '') for c in cols])
        self.conn.commit()
        return True

    # ========== 时间段配置 ==========
    def get_time_slots_config(self):
        """获取时间段配置，返回 dict: { 'winter': [...], 'summer': [...] }"""
        raw = self.get_setting('time_slots_config')
        if raw:
            try:
                return json.loads(raw)
            except:
                pass
        # 默认配置
        default_config = {
            'winter': [
                {"name": "早读", "start": "06:30", "end": "07:25"},
                {"name": "早饭", "start": "07:25", "end": "07:50"},
                {"name": "上1", "start": "08:10", "end": "08:50"},
                {"name": "上2", "start": "09:00", "end": "09:40"},
                {"name": "上3", "start": "09:50", "end": "10:35"},
                {"name": "上4", "start": "10:45", "end": "11:30"},
                {"name": "上5", "start": "11:40", "end": "12:20"},
                {"name": "上6", "start": "12:30", "end": "13:10"},
                {"name": "午饭", "start": "13:10", "end": "14:10"},
                {"name": "下1", "start": "14:10", "end": "14:50"},
                {"name": "下2", "start": "15:00", "end": "15:40"},
                {"name": "下3", "start": "16:10", "end": "16:50"},
                {"name": "下4", "start": "17:00", "end": "17:40"},
                {"name": "晚饭", "start": "17:40", "end": "18:10"},
                {"name": "晚1", "start": "18:30", "end": "19:10"},
                {"name": "晚2", "start": "19:20", "end": "20:00"},
            ],
            'summer': [
                {"name": "早读", "start": "06:30", "end": "07:25"},
                {"name": "早饭", "start": "07:25", "end": "07:50"},
                {"name": "上1", "start": "08:10", "end": "08:50"},
                {"name": "上2", "start": "09:00", "end": "09:40"},
                {"name": "上3", "start": "09:50", "end": "10:35"},
                {"name": "上4", "start": "10:45", "end": "11:30"},
                {"name": "上5", "start": "11:40", "end": "12:20"},
                {"name": "上6", "start": "12:30", "end": "13:10"},
                {"name": "午饭", "start": "13:10", "end": "14:10"},
                {"name": "下1", "start": "14:30", "end": "15:10"},
                {"name": "下2", "start": "15:20", "end": "16:00"},
                {"name": "下3", "start": "16:10", "end": "16:50"},
                {"name": "下4", "start": "17:00", "end": "17:40"},
                {"name": "晚饭", "start": "17:40", "end": "18:10"},
                {"name": "晚1", "start": "18:30", "end": "19:10"},
                {"name": "晚2", "start": "19:20", "end": "20:00"},
            ],
            'active_season': 'winter'
        }
        self.set_setting('time_slots_config', json.dumps(default_config))
        return default_config

    def save_time_slots_config(self, config):
        """保存时间段配置"""
        self.set_setting('time_slots_config', json.dumps(config))

    def get_active_time_slots(self):
        """获取当前活动季节的时间段列表，返回 [(name, start, end), ...]"""
        config = self.get_time_slots_config()
        season = config.get('active_season', 'winter')
        slots = config.get(season, config.get('winter', []))
        return [(s['name'], s['start'], s['end']) for s in slots]

    def close(self):
        self.conn.close()

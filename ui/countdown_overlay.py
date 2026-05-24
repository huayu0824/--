"""
桌面倒计时悬浮窗 - 始终置顶显示距下次上课/下课的倒计时
模式：always（始终显示）/ reminder_only（仅提醒弹出）/ disabled（禁用）
v2.4 修复：
  1. 可拖拽移动位置（不限于角落预设）
  2. 可调整宽度、高度和透明度
  3. 第2周课程不在第1周倒计时中显示
  4. 弹窗位置记忆
"""
import tkinter as tk, threading, time, os, sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 位置映射：(x_offset, y_offset)，负数表示从右侧/底部计算
_POS_MAP = {
    'top-right':    (-20, 20),
    'top-left':     (20, 20),
    'bottom-right': (-20, -160),
    'bottom-left':  (20, -160),
}

class CountdownOverlay:
    """桌面倒计时悬浮窗"""

    def __init__(self, db, callback_refresh_courses=None):
        self.db = db
        self.callback_refresh_courses = callback_refresh_courses
        self.window = None
        self.running = False
        self.thread = None
        self._mode = self.db.get_setting('countdown_mode') or 'always'
        self._reminder_shown_start = set()
        self._reminder_shown_end = set()
        self._hide_timer = None
        # 拖拽状态
        self._drag_data = {'x': 0, 'y': 0, 'win_x': 0, 'win_y': 0}
        self._drag_active = False

    @property
    def mode(self): return self._mode
    @mode.setter
    def mode(self, v): self._mode = v

    # ---------- 判断当前周次 ----------
    @staticmethod
    def _align_to_monday(dt):
        """将任意日期校正到它所在周的周一（周一=0, 周日=6）"""
        return dt - timedelta(days=dt.weekday())

    def _get_current_week_type(self):
        """返回 1=第1周, 2=第2周"""
        try:
            semester_start_str = self.db.get_setting('semester_start')
            if semester_start_str:
                semester_start = datetime.strptime(semester_start_str, '%Y-%m-%d')
            else:
                semester_start = datetime(2026, 2, 23)
            # Bug 修复：对齐到周一，与 main_window.py 保持一致
            semester_start = self._align_to_monday(semester_start)
            today = datetime.now()
            days_diff = (today - semester_start).days
            if days_diff < 0:
                return 1
            week_num = days_diff // 7 + 1
            return 1 if week_num % 2 == 1 else 2
        except:
            return 1

    # ---------- 窗口创建 ----------
    def create_window(self):
        if self.window and self.window.winfo_exists():
            return
        win = tk.Toplevel()
        win.title("课程倒计时")
        win.overrideredirect(True)
        win.attributes('-topmost', True)
        win.attributes('-transparentcolor', '#FF00FF')
        win.configure(bg='#FF00FF')
        self.window = win

        f = tk.Frame(win, bg='#2D2D2D', highlightbackground='#4A90D9',
                     highlightthickness=2, relief=tk.FLAT)
        f.pack(fill=tk.BOTH, expand=True)

        # 标题（可拖拽）
        self.title_label = tk.Label(f, text="📚 课表 (拖拽移动 | 右键调整)",
                                    font=('Microsoft YaHei', 9, 'bold'),
                                    bg='#2D2D2D', fg='#4A90D9', cursor='fleur')
        self.title_label.pack(fill=tk.X, padx=8, pady=(4, 0))
        tk.Frame(f, bg='#4A90D9', height=1).pack(fill=tk.X, padx=5, pady=3)

        # 课程名
        self.course_label = tk.Label(f, text="等待课程...",
                                     font=('Microsoft YaHei', 11, 'bold'),
                                     bg='#2D2D2D', fg='#FFFFFF', wraplength=200)
        self.course_label.pack(padx=10, pady=(0, 2))

        # 倒计时
        self.countdown_label = tk.Label(f, text="--:--:--",
                                        font=('Consolas', 18, 'bold'),
                                        bg='#2D2D2D', fg='#5CB85C')
        self.countdown_label.pack(padx=10, pady=(0, 2))

        # 状态
        self.status_label = tk.Label(f, text="就绪", font=('Microsoft YaHei', 9),
                                     bg='#2D2D2D', fg='#AAAAAA')
        self.status_label.pack(padx=10, pady=(0, 5))

        # 点击回调
        if self.callback_refresh_courses:
            cb = lambda e: self.callback_refresh_courses()
            self.title_label.bind('<Button-1>', cb)
            self.course_label.bind('<Button-1>', cb)

        # === 拖拽绑定 ===
        self.title_label.bind('<Button-1>', self._on_drag_start)
        self.title_label.bind('<B1-Motion>', self._on_drag_move)
        self.title_label.bind('<ButtonRelease-1>', self._on_drag_end)

        # === 右键调整大小/字体 ===
        win.bind('<Button-3>', self._show_context_menu)

        self._set_position()
        win.update_idletasks()
        win.geometry("220x160")

    def _on_drag_start(self, event):
        """开始拖拽"""
        self._drag_active = True
        self._drag_data['x'] = event.x_root
        self._drag_data['y'] = event.y_root
        if self.window:
            self._drag_data['win_x'] = self.window.winfo_x()
            self._drag_data['win_y'] = self.window.winfo_y()

    def _on_drag_move(self, event):
        """拖拽移动"""
        if not self._drag_active or not self.window:
            return
        dx = event.x_root - self._drag_data['x']
        dy = event.y_root - self._drag_data['y']
        new_x = self._drag_data['win_x'] + dx
        new_y = self._drag_data['win_y'] + dy
        # 保证窗口不超出屏幕边缘（留10px边缘）
        sw = self.window.winfo_screenwidth()
        sh = self.window.winfo_screenheight()
        ww = self.window.winfo_width()
        wh = self.window.winfo_height()
        new_x = max(-ww + 20, min(sw - 20, new_x))
        new_y = max(-wh + 20, min(sh - 20, new_y))
        self.window.geometry(f"+{new_x}+{new_y}")

    def _on_drag_end(self, event):
        """拖拽结束 - 保存位置"""
        self._drag_active = False
        if self.window:
            x = self.window.winfo_x()
            y = self.window.winfo_y()
            # 保存自定义位置
            self.db.set_setting('countdown_custom_position', f"{x},{y}")
            self.db.set_setting('countdown_position', 'custom')

    def _show_context_menu(self, event):
        """右键上下文菜单：调整大小"""
        if not self.window:
            return
        menu = tk.Menu(self.window, tearoff=0, bg='#333', fg='white',
                       activebackground='#4A90D9', activeforeground='white',
                       font=('Microsoft YaHei', 9))

        menu.add_command(label="➕ 放大", command=lambda: self._resize(10))
        menu.add_command(label="➖ 缩小", command=lambda: self._resize(-10))
        menu.add_separator()
        menu.add_command(label="🔝 重置到右上角", command=self._reset_position)
        menu.add_separator()
        menu.add_command(label="❌ 关闭悬浮窗", command=self.stop)

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _resize(self, delta):
        """调整悬浮窗大小"""
        if not self.window:
            return
        try:
            cur_w = self.window.winfo_width()
            cur_h = self.window.winfo_height()
            new_w = max(160, min(400, cur_w + delta))
            new_h = max(100, min(300, cur_h + delta // 2))
            self.window.geometry(f"{new_w}x{new_h}")
            # 刷新显示
            self.db.set_setting('countdown_custom_size', f"{new_w}x{new_h}")
        except:
            pass

    def _reset_position(self):
        """重置位置到右上角"""
        self.db.set_setting('countdown_position', 'top-right')
        self.db.set_setting('countdown_custom_position', '')
        self._set_position()

    def _set_position(self):
        pos = self.db.get_setting('countdown_position') or 'top-right'
        sw = self.window.winfo_screenwidth()
        sh = self.window.winfo_screenheight()

        if pos == 'custom':
            custom_pos = self.db.get_setting('countdown_custom_position')
            if custom_pos:
                try:
                    parts = custom_pos.split(',')
                    x, y = int(parts[0]), int(parts[1])
                    self.window.geometry(f"220x160+{x}+{y}")
                    return
                except:
                    pass
            pos = 'top-right'  # fallback

        x_off, y_off = _POS_MAP.get(pos, _POS_MAP['top-right'])
        x = sw + x_off if x_off < 0 else x_off
        y = sh + y_off if y_off < 0 else y_off
        self.window.geometry(f"220x160+{x}+{y}")

    def update_position(self):
        self._set_position()

    # ---------- 显示更新 ----------
    def update_display(self, next_course, countdown_seconds, phase):
        if not self.window or not self.window.winfo_exists():
            return
        loc = next_course.get('location', '')
        text = next_course.get('name', '暂无课程')
        if loc:
            text += f"\n📍 {loc}"
        self.course_label.config(text=text)

        phase_info = {
            'idle':         ('今日无课 🎉', '#888888'),
            'before_class': ('距上课', '#F0AD4E'),
            'in_class':     ('课中', '#5CB85C'),
            'before_end':   ('距下课', '#D9534F'),
        }
        status_text, default_color = phase_info.get(phase, phase_info['idle'])
        self.status_label.config(text=status_text)

        if countdown_seconds >= 0:
            h, r = divmod(countdown_seconds, 3600)
            m, s = divmod(r, 60)
            ts = f"{h:02d}:{m:02d}:{s:02d}"
            color = default_color
            if countdown_seconds <= 60 and phase in ('before_class', 'before_end'):
                color = '#FF4444' if int(time.time()) % 2 else '#FFFFFF'
            self.countdown_label.config(text=ts, fg=color)

    # ---------- 临时弹出（reminder_only 模式） ----------
    def show_temporarily(self, duration_seconds=None):
        if duration_seconds is None:
            duration_seconds = int(self.db.get_setting('countdown_duration') or '8')
        if not self.window or not self.window.winfo_exists():
            self.create_window()
        try: self.window.deiconify(); self.window.lift()
        except: pass
        self._schedule_hide(duration_seconds)

    def _do_show_temporarily(self, course=None):
        if not self.window or not self.window.winfo_exists():
            self.create_window()
        try:
            self.window.deiconify()
            self.window.lift()
            self.window.attributes('-topmost', True)
        except: pass
        self._schedule_hide(int(self.db.get_setting('countdown_duration') or '8'))

    def _schedule_hide(self, seconds):
        if self._hide_timer:
            try: self.window.after_cancel(self._hide_timer)
            except: pass
        self._hide_timer = self.window.after(seconds * 1000, self._hide_window)

    def _hide_window(self):
        if self.window and self.window.winfo_exists():
            try: self.window.withdraw()
            except: pass

    # ---------- 生命周期 ----------
    def start(self):
        self.running = True
        if self._mode == 'disabled':
            return
        if self._mode == 'always':
            self.create_window()
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False
        try:
            if self.window and self.window.winfo_exists():
                self.window.destroy()
        except: pass
        self.window = None

    def restart(self):
        self.stop()
        time.sleep(0.1)
        self.start()

    # ---------- 核心循环 ----------
    @staticmethod
    def _time_to_seconds(t):
        try:
            h, m = t.split(':')
            return int(h) * 3600 + int(m) * 60
        except:
            return 0

    def _run_loop(self):
        cooldown = 0
        while self.running:
            try:
                now = datetime.now()
                cur_sec = now.hour * 3600 + now.minute * 60 + now.second

                # === Bug 6 修复：根据周次过滤课程 ===
                current_week_type = self._get_current_week_type()
                all_courses = self.db.get_active_courses()
                courses = sorted(
                    [c for c in all_courses
                     if c['weekday'] == now.weekday()
                     and c.get('week_type', 0) in (0, current_week_type)],
                    key=lambda c: c['start_time']
                )

                cooldown = max(0, cooldown - 1)

                if not courses:
                    self._safe_update({}, 0, 'idle')
                    self._withdraw_if_reminder()
                else:
                    found, should_popup = False, False
                    popup_course = None

                    for c in courses:
                        ss = self._time_to_seconds(c['start_time'])
                        es = self._time_to_seconds(c['end_time'])
                        rs_s = c.get('remind_before_start', 5)
                        rs_e = c.get('remind_before_end', 5)
                        rss = ss - rs_s * 60
                        res = es - rs_e * 60

                        # 上课前提醒
                        if rss <= cur_sec < ss:
                            self._safe_update(c, ss - cur_sec, 'before_class')
                            found = True
                            if (self._mode == 'reminder_only'
                                and c['id'] not in self._reminder_shown_start
                                and rs_s > 0 and cooldown <= 0):
                                should_popup, popup_course = True, c
                                self._reminder_shown_start.add(c['id'])
                            break
                        # 上课中
                        elif ss <= cur_sec < res:
                            self._safe_update(c, max(0, es - cur_sec), 'in_class')
                            found = True; break
                        # 下课提醒
                        elif res <= cur_sec < es:
                            self._safe_update(c, es - cur_sec, 'before_end')
                            found = True
                            if (self._mode == 'reminder_only'
                                and c['id'] not in self._reminder_shown_end
                                and rs_e > 0 and cooldown <= 0):
                                should_popup, popup_course = True, c
                                self._reminder_shown_end.add(c['id'])
                            break
                        # 还没到
                        elif cur_sec < ss:
                            self._safe_update(c, ss - cur_sec, 'before_class')
                            found = True; break

                    if not found:
                        self._safe_update({}, 0, 'idle')
                        self._withdraw_if_reminder()

                    if should_popup:
                        self._safe_show_temporarily(popup_course)
                        cooldown = 10  # 10秒防抖

            except:
                import traceback; traceback.print_exc()
            time.sleep(1)

    def _withdraw_if_reminder(self):
        if self._mode == 'reminder_only' and self.window and self.window.winfo_exists():
            try: self.window.withdraw()
            except: pass

    def _safe_update(self, course, secs, phase):
        if self.window and self.window.winfo_exists():
            try:
                self.window.after(0, lambda: self.update_display(course, secs, phase))
            except: pass

    def _safe_show_temporarily(self, course=None):
        if self.window:
            try:
                self.window.after(0, lambda c=course: self._do_show_temporarily(c))
            except: pass

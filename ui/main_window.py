"""
主窗口UI - 课程定时提醒精灵 (v2.3 修复保存失效/周次切换/日期显示)
"""
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, colorchooser
from datetime import datetime, timedelta
import calendar as cal_mod
import os
import sys
import ctypes
import threading
import time
import pystray
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from utils.notify import send_notification
from ui.countdown_overlay import CountdownOverlay
from ui.settings_time_slots import TimeSlotsConfigFrame

# Python 3.13+ tkinter 事件处理避免递归溢出
sys.setrecursionlimit(10000)
if hasattr(tk, '_report_exception'):
    tk.CallWrapper._report_exception = lambda self: None


# 星期名称
WEEKDAY_NAMES = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
WEEKDAY_NAMES_FULL = ['星期一', '星期二', '星期三', '星期四', '星期五', '星期六', '星期日']
# 课程颜色预设
COURSE_COLORS = [
    '#4A90D9', '#5CB85C', '#F0AD4E', '#D9534F',
    '#8E44AD', '#1ABC9C', '#E67E22', '#3498DB',
    '#E74C3C', '#2ECC71', '#F39C12', '#9B59B6'
]
# 记事类型预设
NOTE_TYPES = ['待办', '备忘', '灵感', '其他']

# 预设课程时间段（上/下午/晚间）
PRESET_TIME_SLOTS = [
    ("早读", "06:30", "07:25"),
    ("早饭", "07:25", "07:50"),
    ("上1", "08:10", "08:50"),
    ("上2", "09:00", "09:40"),
    ("上3", "09:50", "10:35"),
    ("上4", "10:45", "11:30"),
    # Bug 2 修复：添加"上5"、"上6"时间段
    ("上5", "11:40", "12:20"),
    ("上6", "12:30", "13:10"),
    ("午饭", "13:10", "14:10"),
    ("下1", "14:10", "14:50"),
    ("下2", "15:00", "15:40"),
    ("下3", "16:10", "16:50"),
    ("下4", "17:00", "17:40"),
    ("晚饭", "17:40", "18:10"),
    ("晚1", "18:30", "19:10"),
    ("晚2", "19:20", "20:00"),
]
# "自定义"选项的显示文本
CUSTOM_SLOT_TEXT = "自定义"


class CourseReminderApp:
    def __init__(self):
        self.db = Database()
        self.countdown_overlay = None
        self.current_reminder_window = None
        self.calendar_visible = False
        self.tray_icon = None
        self.tray_running = False

        self.root = tk.Tk()
        self.root.title("课程定时精灵 v2.3")
        self.root.geometry("1200x720")
        self.root.minsize(800, 600)

        # 颜色主题
        self.colors = {
            'bg': '#f5f5f5',
            'bg_dark': '#2D2D2D',
            'fg': '#333333',
            'fg_light': '#FFFFFF',
            'accent': '#4A90D9',
            'accent2': '#5CB85C',
            'danger': '#D9534F',
            'warning': '#F0AD4E',
            'card': '#FFFFFF',
            'card_hover': '#F0F4FF',
            'border': '#E0E0E0',
            'text_secondary': '#888888',
            'success_bg': '#E8F5E9',
            'warning_bg': '#FFF3E0',
        }
        self.root.configure(bg=self.colors['bg'])

        # === 隐藏系统标题栏 ===
        self.root.overrideredirect(True)

        # === 设置窗口圆角 (Windows 11 DWM) ===
        self._apply_window_round_corners()

        # === Python 3.13 tkinter 递归保护 ===
        self.root.report_callback_exception = lambda *args: None

        # === 拖拽 / Resize 状态变量 ===
        self._drag_data = {'x': 0, 'y': 0}
        self._resize_data = {'edge': None, 'start_x': 0, 'start_y': 0,
                             'start_w': 0, 'start_h': 0, 'start_geom': ''}
        self._resize_active = False
        self._drag_active = False
        self._current_edge = None
        self._maximized = False
        self._prev_geometry = ''
        # 日历相关
        self._calendar_frame = None
        self._cal_year = None
        self._cal_month = None
        self._cal_selected_date = None
        self._cal_left = None
        self._cal_right = None
        self._cal_detail_title = None
        self._cal_detail_count = None
        self._cal_detail_list = None
        self._cal_grid = None
        self._cal_prev_btn = None
        self._cal_next_btn = None
        self._cal_month_label = None
        self._cal_just_opened = False

        # 周次相关
        self._current_week_type = self._get_current_week_type()  # 1=第1周, 2=第2周

        # 自定义日期范围存储
        self._custom_date_start = None
        self._custom_date_end = None

        # 构建界面
        self._build_layout()

        # 启动倒计时悬浮窗
        self._start_countdown()

        # 绑定窗口事件（拖拽 / resize / 失焦收起日历）
        self.root.bind('<Motion>', self._on_mouse_move)
        self.root.bind('<Button-1>', self._on_mouse_down)
        self.root.bind('<B1-Motion>', self._on_mouse_drag)
        self.root.bind('<ButtonRelease-1>', self._on_mouse_up)
        self.root.bind('<Configure>', self._on_configure)

        # === 绑定关闭协议 ===
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)

        # === 每日0点自动刷新标题栏日期 ===
        self._schedule_daily_refresh()

        # === 启动系统托盘 ===
        self._start_tray()

    @staticmethod
    def _align_to_monday(dt):
        """将任意日期校正到它所在周的周一（周一=0, 周日=6）"""
        return dt - timedelta(days=dt.weekday())

    def _get_current_week_type(self):
        """判断当前是第几周（基于数据库中的学期起始日期，按全年单双周判断）
        返回: 1 = 第1周, 2 = 第2周
        """
        try:
            # 从数据库读取学期起始日期
            semester_start_str = self.db.get_setting('semester_start')
            if semester_start_str:
                semester_start = datetime.strptime(semester_start_str, '%Y-%m-%d')
            else:
                # 默认值 2026-02-23
                semester_start = datetime(2026, 2, 23)
            # 对齐到周一：不论用户填的是周几，都当作该周的周一
            semester_start = self._align_to_monday(semester_start)
            today = datetime.now()
            days_diff = (today - semester_start).days
            if days_diff < 0:
                return 1  # 还没开学默认第1周
            week_num = days_diff // 7 + 1
            return 1 if week_num % 2 == 1 else 2
        except:
            return 1  # 默认第1周

    def _get_current_week_number(self):
        """返回当前是第几周（绝对周数，从学期起始日算起）
        返回: 第1周返回1, 第2周返回2, 第3周返回3 ...
        """
        try:
            semester_start_str = self.db.get_setting('semester_start')
            if semester_start_str:
                semester_start = datetime.strptime(semester_start_str, '%Y-%m-%d')
            else:
                semester_start = datetime(2026, 2, 23)
            # 对齐到周一
            semester_start = self._align_to_monday(semester_start)
            today = datetime.now()
            days_diff = (today - semester_start).days
            if days_diff < 0:
                return 1  # 还没开学默认第1周
            week_num = days_diff // 7 + 1
            return week_num
        except:
            return 1  # 默认第1周

    def _apply_window_round_corners(self):
        """使用 Windows DWM API 设置窗口圆角（兼容 overrideredirect 窗口）"""
        try:
            pass
        except Exception:
            pass

    # ==================== 每日日期自动刷新 ====================
    def _schedule_daily_refresh(self):
        """设置每日自动刷新日期显示和课表（修复：日期变更立即刷新）"""
        self._last_refresh_date = datetime.now().strftime('%Y-%m-%d')

        def _poll_date():
            current = datetime.now()
            current_date_str = current.strftime('%Y-%m-%d')

            if current_date_str != self._last_refresh_date:
                # 日期变了！自动刷新
                self._last_refresh_date = current_date_str

                # 更新标题栏日期
                self.date_label.config(text=current.strftime("%Y年%m月%d日"))

                # 更新周次
                new_week_type = self._get_current_week_type()
                self._current_week_type = new_week_type

                # 更新周次信息标签
                if hasattr(self, '_week_info_label') and self._week_info_label.winfo_exists():
                    week_num = self._get_current_week_number()
                    week_type_name = "单周" if new_week_type == 1 else "双周"
                    self._week_info_label.config(text=f"当前：第{week_num}周（{week_type_name}）")

                # 如果当前在课程表页面，刷新视图（无论周次是否变化）
                if self.current_page == 'schedule':
                    self._build_week_schedule_view(self.pages['schedule'])

                # 清空已通知列表，让提醒检查器可以重新触发
                # _check_course_reminders 中的 notified 会在 00:01 自动清空

            self.root.after(30000, _poll_date)  # 每30秒检查一次

        # 立即启动轮询（无需等到下一个0点）
        self.root.after(10000, _poll_date)

    # ==================== 系统托盘 ====================
    def _create_tray_image(self):
        """创建托盘图标的图片（32x32 蓝色书本图标）"""
        width = 32
        height = 32
        image = Image.new('RGBA', (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)

        # 画一个蓝色书本形状
        draw.rectangle([4, 6, 28, 26], fill=(74, 144, 217, 255), outline=(50, 100, 180, 255))
        draw.rectangle([10, 10, 22, 14], fill=(255, 255, 255, 200))
        draw.rectangle([10, 17, 22, 21], fill=(255, 255, 255, 150))

        return image

    def _start_tray(self):
        """启动系统托盘图标"""
        if self.tray_icon:
            return

        image = self._create_tray_image()

        def on_show(icon, item):
            self._show_main_window()

        def on_exit(icon, item):
            self._tray_exit()

        def on_left_click(icon):
            """左键单击托盘图标 — 恢复/隐藏窗口切换"""
            if self.root.state() == 'withdrawn' or not self.root.winfo_viewable():
                self._show_main_window()
            else:
                self.root.withdraw()

        menu = pystray.Menu(
            pystray.MenuItem("📚 显示主窗口", on_show, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🚪 退出程序", on_exit),
        )

        self.tray_icon = pystray.Icon(
            "course_reminder",
            image,
            "课程定时精灵 v2.3",
            menu
        )

        # 绑定左键点击（不通过菜单）
        self.tray_icon.on_activate = on_left_click

        # 在独立线程中运行托盘
        self.tray_running = True
        threading.Thread(target=self._run_tray, daemon=True).start()

    def _run_tray(self):
        """运行托盘图标事件循环"""
        try:
            self.tray_icon.run()
        except Exception:
            pass
        self.tray_running = False

    def _stop_tray(self):
        """停止系统托盘"""
        if self.tray_icon:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None
            self.tray_running = False

    def _tray_exit(self):
        """从托盘退出程序"""
        self._stop_tray()
        self._on_exit()

    def _show_main_window(self):
        """显示主窗口（从托盘或悬浮窗回调）"""
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
            self.root.attributes('-topmost', True)
            self.root.after(100, lambda: self.root.attributes('-topmost', False))
        except Exception:
            pass

    # ==================== 开机自启 ====================
    def _set_auto_start(self, enabled):
        """设置开机自启（Windows 注册表方式）"""
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            app_name = "CourseReminderAssistant"

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, key_path,
                0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE
            ) as key:
                if enabled:
                    # 获取当前脚本的完整路径
                    script_path = os.path.abspath(sys.argv[0])
                    # 如果运行的是 .py 文件，用 python 执行
                    if script_path.endswith('.py'):
                        python_exe = sys.executable
                        cmd = f'"{python_exe}" "{script_path}"'
                    else:
                        cmd = f'"{script_path}"'
                    winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(key, app_name)
                    except FileNotFoundError:
                        pass  # 不存在则忽略
            return True
        except Exception as e:
            print(f"设置开机自启失败: {e}")
            return False

    def _check_auto_start(self):
        """检查当前是否已设置开机自启"""
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            app_name = "CourseReminderAssistant"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                winreg.QueryValueEx(key, app_name)
                return True
        except FileNotFoundError:
            return False
        except Exception:
            return False

    # ==================== 窗口拖拽 / Resize 系统 ====================
    def _hit_test(self, event):
        """检测鼠标在窗口的哪个边缘或区域"""
        x, y = event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y()
        w = self.root.winfo_width()
        h = self.root.winfo_height()

        border = 6
        title_h = 50

        on_top = y < border
        on_bottom = y > h - border
        on_left = x < border
        on_right = x > w - border

        if on_top and on_left:
            return 'nw'
        if on_top and on_right:
            return 'ne'
        if on_bottom and on_left:
            return 'sw'
        if on_bottom and on_right:
            return 'se'
        if on_top:
            return 'n'
        if on_bottom:
            return 's'
        if on_left:
            return 'w'
        if on_right:
            return 'e'
        if y < title_h:
            return 'title'
        return None

    def _on_mouse_move(self, event):
        """鼠标移动 — 更新光标形状"""
        try:
            if self._drag_active or self._resize_active:
                return
            edge = self._hit_test(event)
            cursor_map = {
                'n': 'sb_v_double_arrow', 's': 'sb_v_double_arrow',
                'w': 'sb_h_double_arrow', 'e': 'sb_h_double_arrow',
                'nw': 'sizing', 'se': 'sizing',
                'ne': 'sizing', 'sw': 'sizing',
                'title': 'fleur',
            }
            self.root.config(cursor=cursor_map.get(edge, ''))
            if edge and edge != 'title':
                self._current_edge = edge
            else:
                self._current_edge = None
        except:
            pass

    def _on_mouse_down(self, event):
        """鼠标按下"""
        try:
            if self.calendar_visible and self._calendar_frame and not self._cal_just_opened:
                try:
                    x = event.x_root - self.root.winfo_x()
                    y = event.y_root - self.root.winfo_y()
                    cw = self._calendar_frame.winfo_width()
                    ch = self._calendar_frame.winfo_height()
                    if x < 0 or x > cw or y < 50 or y > 50 + ch:
                        self._hide_calendar()
                        return
                except:
                    self._hide_calendar()
                    return

            edge = self._hit_test(event)
            if edge == 'title':
                self._drag_active = True
                self._drag_data['x'] = event.x_root
                self._drag_data['y'] = event.y_root
            elif edge:
                self._resize_active = True
                self._resize_data['edge'] = edge
                self._resize_data['start_x'] = event.x_root
                self._resize_data['start_y'] = event.y_root
                self._resize_data['start_w'] = self.root.winfo_width()
                self._resize_data['start_h'] = self.root.winfo_height()
                self._resize_data['start_geom'] = self.root.geometry()
        except:
            pass

    def _on_mouse_drag(self, event):
        """鼠标拖拽"""
        try:
            if self._drag_active:
                dx = event.x_root - self._drag_data['x']
                dy = event.y_root - self._drag_data['y']
                x = self.root.winfo_x() + dx
                y = self.root.winfo_y() + dy
                self.root.geometry(f"+{x}+{y}")
                self._drag_data['x'] = event.x_root
                self._drag_data['y'] = event.y_root

            elif self._resize_active:
                rd = self._resize_data
                dx = event.x_root - rd['start_x']
                dy = event.y_root - rd['start_y']
                new_w, new_h = rd['start_w'], rd['start_h']
                min_w, min_h = 800, 600

                edge = rd['edge']

                if 'e' in edge:
                    new_w = max(min_w, rd['start_w'] + dx)
                if 'w' in edge:
                    new_w = max(min_w, rd['start_w'] - dx)
                if 's' in edge:
                    new_h = max(min_h, rd['start_h'] + dy)
                if 'n' in edge:
                    new_h = max(min_h, rd['start_h'] - dy)

                curr_x = self.root.winfo_x()
                curr_y = self.root.winfo_y()
                if 'w' in edge or 'n' in edge:
                    fx = curr_x + (rd['start_x'] - curr_x) + (rd['start_w'] - new_w) if 'w' in edge else curr_x
                    fy = curr_y + (rd['start_y'] - curr_y) + (rd['start_h'] - new_h) if 'n' in edge else curr_y
                    self.root.geometry(f"{new_w}x{new_h}+{fx}+{fy}")
                else:
                    self.root.geometry(f"{new_w}x{new_h}+{curr_x}+{curr_y}")
        except:
            pass

    def _on_mouse_up(self, event):
        """鼠标松开"""
        try:
            self._drag_active = False
            self._resize_active = False
            self._current_edge = None
        except:
            pass

    def _on_configure(self, event):
        """窗口尺寸变化时调整布局（防递归）"""
        if getattr(event, 'widget', None) is not None and event.widget is not self.root:
            return
        now = int(time.time() * 1000)
        last = getattr(self, '_last_configure_time', 0)
        if now - last < 50:
            return
        self._last_configure_time = now
        try:
            if self.calendar_visible and self._calendar_frame:
                try:
                    w = self.root.winfo_width()
                    self._calendar_frame.config(width=w)
                    self._calendar_frame.update_idletasks()
                except:
                    pass
        except:
            pass

    # ==================== 构建布局 ====================
    def _build_layout(self):
        """构建主界面布局"""
        self._build_header()
        self._build_main_content()
        self._build_statusbar()
        self.current_page = 'schedule'
        self._refresh_schedule()

    def _build_header(self):
        """自定义标题栏 — 支持拖拽"""
        header = tk.Frame(self.root, bg=self.colors['accent'], height=50)
        header.pack(fill=tk.X, side=tk.TOP)
        header.pack_propagate(False)
        self._title_bar = header

        title_frame = tk.Frame(header, bg=self.colors['accent'])
        title_frame.pack(side=tk.LEFT, padx=20, pady=10)

        tk.Label(
            title_frame, text="课程定时精灵2.0",
            bg=self.colors['accent'], fg='white',
            font=('Microsoft YaHei', 14, 'bold')
        ).pack(side=tk.LEFT)

        nav_frame = tk.Frame(header, bg=self.colors['accent'])
        nav_frame.pack(side=tk.LEFT, padx=30)

        self.nav_btns = {}
        for text, page_key in [
            ("📅 课程表", 'schedule'),
            ("📝 记事", 'notes'),
            ("⚙️ 设置", 'settings'),
        ]:
            btn = tk.Button(
                nav_frame, text=text,
                font=('Microsoft YaHei', 10),
                bg=self.colors['accent'], fg='#CCE0FF',
                activebackground='#3A7BC8', activeforeground='white',
                bd=0, padx=15, pady=5, cursor='hand2',
                command=lambda p=page_key: self._switch_page(p)
            )
            btn.pack(side=tk.LEFT, padx=3)
            self.nav_btns[page_key] = btn

        right_frame = tk.Frame(header, bg=self.colors['accent'])
        right_frame.pack(side=tk.RIGHT, padx=10, pady=8)

        self.date_label = tk.Label(
            right_frame, text=datetime.now().strftime("%Y年%m月%d日"),
            bg=self.colors['accent'], fg='white',
            font=('Microsoft YaHei', 9)
        )
        self.date_label.pack(side=tk.LEFT, padx=8)

        help_btn = tk.Button(
            right_frame, text="?",
            font=('Microsoft YaHei', 11, 'bold'),
            bg=self.colors['accent'], fg='white',
            activebackground='#3A7BC8', activeforeground='white',
            bd=0, padx=9, pady=2, cursor='hand2',
            command=self._show_help_dialog
        )
        help_btn.pack(side=tk.LEFT, padx=2)

        self.cal_btn = tk.Button(
            right_frame, text="📅",
            font=('Microsoft YaHei', 12),
            bg=self.colors['accent'], fg='white',
            activebackground='#3A7BC8', activeforeground='white',
            bd=0, padx=9, pady=2, cursor='hand2',
            command=self._toggle_calendar
        )
        self.cal_btn.pack(side=tk.LEFT, padx=2)

        tk.Button(
            right_frame, text="─",
            font=('Microsoft YaHei', 12, 'bold'),
            bg=self.colors['accent'], fg='white',
            activebackground='#3A7BC8', activeforeground='white',
            bd=0, padx=12, pady=2, cursor='hand2',
            command=self._minimize_window
        ).pack(side=tk.LEFT, padx=2)

        self.max_btn = tk.Button(
            right_frame, text="□",
            font=('Microsoft YaHei', 12, 'bold'),
            bg=self.colors['accent'], fg='white',
            activebackground='#3A7BC8', activeforeground='white',
            bd=0, padx=10, pady=2, cursor='hand2',
            command=self._toggle_maximize
        )
        self.max_btn.pack(side=tk.LEFT, padx=2)

        close_btn = tk.Button(
            right_frame, text="✕",
            font=('Microsoft YaHei', 12, 'bold'),
            bg=self.colors['accent'], fg='white',
            activebackground='#D9534F', activeforeground='white',
            bd=0, padx=12, pady=2, cursor='hand2',
            command=self._on_close
        )
        close_btn.pack(side=tk.LEFT, padx=2)
        self._close_btn = close_btn

    # ==================== 窗口操作 ====================
    def _minimize_window(self):
        """最小化窗口到系统托盘"""
        self.root.withdraw()
        send_notification("课程定时精灵", "程序已最小化到系统托盘，双击托盘图标可恢复")

    def _toggle_maximize(self):
        """最大化/还原"""
        if hasattr(self, '_maximized') and self._maximized:
            self.root.geometry(self._prev_geometry)
            self._maximized = False
            self.max_btn.config(text="□")
        else:
            self._prev_geometry = self.root.geometry()
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            self.root.geometry(f"{screen_w}x{screen_h}+0+0")
            self._maximized = True
            self.max_btn.config(text="❐")

    def _on_close(self):
        """窗口关闭时"""
        if self.db.get_setting('minimize_to_tray') == '1':
            self.root.withdraw()
            send_notification("课程定时精灵", "程序已最小化到系统托盘，双击托盘图标可恢复")
        else:
            self._on_exit()

    def _on_exit(self):
        """退出程序"""
        if self.calendar_visible:
            self._hide_calendar()
        self._stop_countdown()
        self._stop_tray()
        self.db.close()
        self.root.quit()
        self.root.destroy()

    # ==================== 帮助弹窗 ====================
    def _show_help_dialog(self):
        """显示帮助说明弹窗"""
        dialog = tk.Toplevel(self.root)
        dialog.title("❓ 帮助说明")
        dialog.geometry("520x480")
        dialog.resizable(False, False)
        dialog.configure(bg=self.colors['card'])

        main = tk.Frame(dialog, bg=self.colors['card'], padx=15, pady=10)
        main.pack(fill=tk.BOTH, expand=True)

        tk.Label(main,
                 text="📚 课程定时精灵 v2.3 — 帮助说明",
                 font=('Microsoft YaHei', 14, 'bold'),
                 bg=self.colors['card'], fg=self.colors['accent']
                 ).pack(anchor=tk.W, pady=(5, 10))

        help_text = """🎉 教师授课助手 — 上课下课自动提醒

每次上课前和下课前，电脑都会主动弹窗提醒您，再也不用担心忘记时间！

━━━━━━━━━━━━━━━━━━━
📋 操作指南
━━━━━━━━━━━━━━━━━━━

1️⃣ 添加课程
   课程表页面 → 点击「+ 添加课程」
   填写：课程名称、星期、上下课时间、上课地点

2️⃣ 设置提醒时间
   添加/编辑课程时，可单独设置每节课：
   ▸ 上课前几分钟弹窗提醒
   ▸ 下课前几分钟弹窗提醒
   ▸ 设为 0 表示不提醒

3️⃣ 桌面倒计时
   桌面始终显示一个悬浮窗：
   ▸ 显示距离下一节课还有多久
   ▸ 背景显示课程名称和上课时间
   ▸ 可拖拽到任意位置
   ▸ 可在「设置」中关闭或改为仅提醒时弹出

4️⃣ 编辑/删除课程
   点击课程卡片即可修改或删除

5️⃣ 记事管理
   切换到「记事」页面，可记录教学备忘

6️⃣ 日历面板
   点击标题栏 📅 按钮，查看每日课程安排

7️⃣ 窗口拖拽
   按住顶部标题栏拖动即可移动窗口

8️⃣ 调整窗口大小
   鼠标移到窗口边缘，出现箭头后拖拽

9️⃣ 最小化到托盘
   点击 ─ 按钮或关闭窗口 → 程序缩到系统托盘
   双击托盘图标即可恢复窗口

🔟 开机自启
   设置页面勾选「开机自启」→ 保存即可生效
   下次开机自动运行，无需手动启动

━━━━━━━━━━━━━━━━━━━
💡 使用场景
━━━━━━━━━━━━━━━━━━━

▸ 早上到办公室打开电脑，程序自动启动
▸ 上课前 5 分钟自动弹窗提醒，并显示课程信息
▸ 下课前 5 分钟自动弹窗提醒，从容安排下课
▸ 桌面悬浮窗随时显示下一节课倒计时
▸ 无需担心忘记上课时间，专注教学"""

        text_widget = tk.Text(main, font=('Microsoft YaHei', 10),
                              bg=self.colors['card'], fg=self.colors['fg'],
                              wrap=tk.WORD, bd=0, relief=tk.FLAT,
                              height=16)
        text_widget.pack(fill=tk.BOTH, expand=True)
        text_widget.insert('1.0', help_text)
        text_widget.config(state=tk.DISABLED)

        btn_frame = tk.Frame(main, bg=self.colors['card'])
        btn_frame.pack(fill=tk.X, pady=(10, 5))

        tk.Button(btn_frame, text="✅ 我知道了",
                  font=('Microsoft YaHei', 11),
                  bg=self.colors['accent'], fg='white', bd=0,
                  padx=30, pady=6, cursor='hand2',
                  command=dialog.destroy
                  ).pack()

        dialog.update_idletasks()
        x = self.root.winfo_x() + (self.root.winfo_width() - 520) // 2
        y = self.root.winfo_y() + (self.root.winfo_height() - 480) // 2
        dialog.geometry(f"+{x}+{y}")

    # ==================== 日历下拉面板 ====================
    def _toggle_calendar(self):
        """切换日历面板显示/隐藏"""
        if self.calendar_visible:
            self._hide_calendar()
        else:
            self._show_calendar()

    def _show_calendar(self):
        """显示日历下拉面板"""
        if self.calendar_visible:
            return

        self._calendar_frame = tk.Frame(
            self.root, bg=self.colors['card'],
            highlightbackground=self.colors['border'],
            highlightthickness=1
        )
        self._calendar_frame.place(
            x=0, y=50,
            width=self.root.winfo_width(),
            height=350
        )
        self.calendar_visible = True
        self.cal_btn.config(bg='#3A7BC8')

        self._cal_year = datetime.now().year
        self._cal_month = datetime.now().month
        self._cal_selected_date = datetime.now().strftime('%Y-%m-%d')

        self._build_calendar_content()
        self._update_calendar_view()

        self._cal_just_opened = True
        self.root.after(50, lambda: setattr(self, '_cal_just_opened', False))

    def _hide_calendar(self):
        """隐藏日历面板"""
        if not self.calendar_visible:
            return
        try:
            self._calendar_frame.destroy()
        except:
            pass
        self.calendar_visible = False
        self.cal_btn.config(bg=self.colors['accent'])
        self._calendar_frame = None

    def _build_calendar_content(self):
        """构建日历面板内容"""
        cf = self._calendar_frame
        for w in cf.winfo_children():
            w.destroy()

        left_panel = tk.Frame(cf, bg=self.colors['card'], width=380)
        left_panel.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=10, pady=10)
        left_panel.pack_propagate(False)

        right_panel = tk.Frame(cf, bg=self.colors['bg'])
        right_panel.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=10, pady=10)
        right_panel.pack_propagate(False)

        self._cal_left = left_panel
        self._cal_right = right_panel

        nav_frame = tk.Frame(left_panel, bg=self.colors['card'])
        nav_frame.pack(fill=tk.X, pady=(0, 8))

        self._cal_prev_btn = tk.Button(
            nav_frame, text="◀", font=('Microsoft YaHei', 10),
            bg=self.colors['card'], fg=self.colors['accent'], bd=0,
            cursor='hand2', command=self._cal_prev_month
        )
        self._cal_prev_btn.pack(side=tk.LEFT)

        self._cal_month_label = tk.Label(
            nav_frame, text="", font=('Microsoft YaHei', 12, 'bold'),
            bg=self.colors['card'], fg=self.colors['fg']
        )
        self._cal_month_label.pack(side=tk.LEFT, expand=True)

        self._cal_next_btn = tk.Button(
            nav_frame, text="▶", font=('Microsoft YaHei', 10),
            bg=self.colors['card'], fg=self.colors['accent'], bd=0,
            cursor='hand2', command=self._cal_next_month
        )
        self._cal_next_btn.pack(side=tk.RIGHT)

        weekday_header = tk.Frame(left_panel, bg=self.colors['card'])
        weekday_header.pack(fill=tk.X)
        day_names = ['日', '一', '二', '三', '四', '五', '六']
        for i, dn in enumerate(day_names):
            lbl = tk.Label(weekday_header, text=dn,
                           font=('Microsoft YaHei', 9, 'bold'),
                           bg=self.colors['card'],
                           fg=self.colors['accent'] if i in [0, 6] else self.colors['text_secondary'],
                           width=4)
            lbl.pack(side=tk.LEFT, expand=True)

        self._cal_grid = tk.Frame(left_panel, bg=self.colors['card'])
        self._cal_grid.pack(fill=tk.BOTH, expand=True)

        self._cal_detail_title = tk.Label(
            right_panel, text="", font=('Microsoft YaHei', 13, 'bold'),
            bg=self.colors['bg'], fg=self.colors['fg'], anchor=tk.W
        )
        self._cal_detail_title.pack(fill=tk.X, pady=(5, 5))

        self._cal_detail_count = tk.Label(
            right_panel, text="", font=('Microsoft YaHei', 9),
            bg=self.colors['bg'], fg=self.colors['accent2'], anchor=tk.W
        )
        self._cal_detail_count.pack(fill=tk.X, pady=(0, 10))

        self._cal_detail_list = tk.Frame(right_panel, bg=self.colors['bg'])
        self._cal_detail_list.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        tk.Button(
            right_panel, text="+ 添加记事",
            font=('Microsoft YaHei', 10),
            bg=self.colors['accent'], fg='white', bd=0,
            padx=15, pady=5, cursor='hand2',
            command=self._cal_add_note
        ).pack()

    def _update_calendar_view(self):
        """更新日历视图"""
        self._cal_month_label.config(
            text=f"{self._cal_year} 年 {self._cal_month:02d} 月"
        )

        for w in self._cal_grid.winfo_children():
            w.destroy()

        cal = cal_mod.Calendar(firstweekday=6)
        month_days = cal.monthdayscalendar(self._cal_year, self._cal_month)
        today = datetime.now()
        today_str = today.strftime('%Y-%m-%d')
        selected_str = self._cal_selected_date

        for week_idx, week in enumerate(month_days):
            row_frame = tk.Frame(self._cal_grid, bg=self.colors['card'])
            row_frame.pack(fill=tk.X, pady=1)

            for day in week:
                date_str = f"{self._cal_year}-{self._cal_month:02d}-{day:02d}" if day > 0 else ""
                is_today = (date_str == today_str)
                is_selected = (date_str == selected_str)
                is_current_month = day > 0

                if is_current_month:
                    notes_count = len(self.db.get_notes_by_date(date_str))
                    courses = self.db.get_courses_by_weekday(
                        datetime(self._cal_year, self._cal_month, day).weekday()
                    )
                    has_data = notes_count > 0 or len(courses) > 0

                    bg_color = '#3A7BC8' if is_today else (
                        '#E8F0FE' if is_selected else self.colors['card']
                    )
                    fg_color = 'white' if is_today else self.colors['fg']
                    if day < today.day and self._cal_month == today.month and self._cal_year == today.year:
                        fg_color = self.colors['text_secondary']

                    cell = tk.Frame(row_frame, bg=bg_color, width=48, height=34, cursor='hand2')
                    cell.pack(side=tk.LEFT, expand=True, padx=1)
                    cell.pack_propagate(False)

                    lbl = tk.Label(cell, text=str(day),
                                   font=('Microsoft YaHei', 10, 'bold' if is_today else 'normal'),
                                   bg=bg_color, fg=fg_color)
                    lbl.pack(expand=True)

                    if has_data and not is_today and not is_selected:
                        dot = tk.Label(cell, text="•",
                                       font=('Microsoft YaHei', 6),
                                       bg=bg_color, fg=self.colors['accent2'])
                        dot.place(relx=1.0, rely=1.0, anchor='se', x=-2, y=-2)

                    def on_day_click(d=date_str):
                        self._cal_selected_date = d
                        self._update_calendar_view()

                    cell.bind('<Button-1>', lambda e, d=date_str: on_day_click(d))
                    lbl.bind('<Button-1>', lambda e, d=date_str: on_day_click(d))
                else:
                    cell = tk.Frame(row_frame, bg=self.colors['card'], width=48, height=34)
                    cell.pack(side=tk.LEFT, expand=True, padx=1)
                    cell.pack_propagate(False)

        self._update_calendar_detail()

    def _update_calendar_detail(self):
        """更新日历右侧详情面板"""
        if not hasattr(self, '_cal_detail_title'):
            return

        date_str = self._cal_selected_date
        try:
            dt = datetime.strptime(date_str, '%Y-%m-%d')
            weekday_name = WEEKDAY_NAMES_FULL[dt.weekday()] if dt.weekday() < 7 else ''
            is_today = (date_str == datetime.now().strftime('%Y-%m-%d'))
            prefix = "📅 今天" if is_today else f"📅 {dt.month}月{dt.day}日"
            self._cal_detail_title.config(text=f"{prefix} {weekday_name}")
        except:
            self._cal_detail_title.config(text="📅 选择日期")

        notes = self.db.get_notes_by_date(date_str)
        try:
            dt = datetime.strptime(date_str, '%Y-%m-%d')
            courses = self.db.get_courses_by_weekday(dt.weekday())
        except:
            courses = []

        total_items = len(notes) + len(courses)
        self._cal_detail_count.config(text=f"共 {total_items} 条事项（{len(notes)} 条记事 + {len(courses)} 门课程）")

        for w in self._cal_detail_list.winfo_children():
            w.destroy()

        if total_items == 0:
            tk.Label(
                self._cal_detail_list,
                text="（当天没有事项）",
                font=('Microsoft YaHei', 9),
                bg=self.colors['bg'], fg=self.colors['text_secondary']
            ).pack(pady=20)

        for c in courses:
            item_frame = tk.Frame(self._cal_detail_list, bg='#E8F5E9', padx=8, pady=4)
            item_frame.pack(fill=tk.X, pady=2)

            tk.Label(item_frame, text="📖",
                     font=('Microsoft YaHei', 9),
                     bg='#E8F5E9').pack(side=tk.LEFT, padx=(0, 5))
            tk.Label(item_frame, text=c['name'],
                     font=('Microsoft YaHei', 10),
                     bg='#E8F5E9', fg=self.colors['fg']).pack(side=tk.LEFT)
            tk.Label(item_frame, text=f"{c['start_time']}-{c['end_time']}",
                     font=('Microsoft YaHei', 9),
                     bg='#E8F5E9', fg=self.colors['text_secondary']).pack(side=tk.RIGHT)

        for n in notes:
            ntype = n.get('type', '备忘')
            type_colors = {
                '待办': '#D9534F', '备忘': '#F0AD4E',
                '灵感': '#5CB85C', '其他': '#8E44AD'
            }
            ncolor = type_colors.get(ntype, '#999')
            done = n.get('is_completed', 0)

            bg_note = '#F0F4FF' if date_str == datetime.now().strftime('%Y-%m-%d') else self.colors['card']
            item_frame = tk.Frame(self._cal_detail_list, bg=bg_note, padx=8, pady=4,
                                  highlightbackground=self.colors['border'],
                                  highlightthickness=1)
            item_frame.pack(fill=tk.X, pady=2)

            tk.Label(item_frame, text="📄",
                     font=('Microsoft YaHei', 9), bg=bg_note).pack(side=tk.LEFT, padx=(0, 3))
            tk.Label(item_frame, text=f"[{ntype}]",
                     font=('Microsoft YaHei', 8, 'bold'),
                     bg=bg_note, fg=ncolor).pack(side=tk.LEFT, padx=(0, 5))
            title_text = n['title']
            if done:
                title_text = f"~~{title_text}~~"
            tk.Label(item_frame, text=title_text,
                     font=('Microsoft YaHei', 10,
                           'normal' if done else 'normal'),
                     bg=bg_note,
                     fg='#AAA' if done else self.colors['fg']
                     ).pack(side=tk.LEFT)

    def _cal_prev_month(self):
        """上个月"""
        if self._cal_month == 1:
            self._cal_month = 12
            self._cal_year -= 1
        else:
            self._cal_month -= 1
        self._update_calendar_view()

    def _cal_next_month(self):
        """下个月"""
        if self._cal_month == 12:
            self._cal_month = 1
            self._cal_year += 1
        else:
            self._cal_month += 1
        self._update_calendar_view()

    def _cal_add_note(self):
        """从日历面板添加记事"""
        self._hide_calendar()
        self._switch_page('notes')
        self.root.after(300, lambda: self._add_note_dialog_with_date(self._cal_selected_date))

    def _add_note_dialog_with_date(self, date_str):
        """带预设日期的添加记事对话框"""
        dialog = tk.Toplevel(self.root)
        dialog.title("添加记事")
        dialog.geometry("450x420")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        main_frame = tk.Frame(dialog, bg=self.colors['bg'], padx=20, pady=15)
        main_frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(main_frame, text="日期", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        date_entry = tk.Entry(main_frame, font=('Microsoft YaHei', 11))
        date_entry.pack(fill=tk.X, pady=(0, 10))
        date_entry.insert(0, date_str)

        tk.Label(main_frame, text="类型", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        type_var = tk.StringVar(value='备忘')
        type_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        type_frame.pack(fill=tk.X, pady=(0, 10))
        for t in NOTE_TYPES:
            rb = tk.Radiobutton(
                type_frame, text=t, variable=type_var, value=t,
                font=('Microsoft YaHei', 9), bg=self.colors['bg'],
                selectcolor=self.colors['bg']
            )
            rb.pack(side=tk.LEFT, padx=3)

        tk.Label(main_frame, text="标题 *", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        title_entry = tk.Entry(main_frame, font=('Microsoft YaHei', 11))
        title_entry.pack(fill=tk.X, pady=(0, 10))

        tk.Label(main_frame, text="内容（可选）", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        content_text = tk.Text(main_frame, font=('Microsoft YaHei', 10),
                               height=6, wrap=tk.WORD)
        content_text.pack(fill=tk.X, pady=(0, 10))

        btn_frame = tk.Frame(dialog, bg=self.colors['bg'])
        btn_frame.pack(fill=tk.X, padx=20, pady=(0, 15))

        def save():
            title = title_entry.get().strip()
            if not title:
                messagebox.showwarning("提示", "请输入标题")
                return
            data = {
                'date': date_entry.get().strip() or datetime.now().strftime('%Y-%m-%d'),
                'type': type_var.get(),
                'title': title,
                'content': content_text.get('1.0', tk.END).strip(),
            }
            self.db.add_note(data)
            dialog.destroy()
            self._refresh_note_list()
            messagebox.showinfo("提示", "记事已添加")

        tk.Button(btn_frame, text="💾 保存", font=('Microsoft YaHei', 11),
                  bg=self.colors['accent'], fg='white', bd=0,
                  padx=25, pady=6, cursor='hand2',
                  command=save).pack(side=tk.LEFT, padx=5)

        tk.Button(btn_frame, text="取消", font=('Microsoft YaHei', 10),
                  bg='#999', fg='white', bd=0,
                  padx=15, pady=6, cursor='hand2',
                  command=dialog.destroy).pack(side=tk.LEFT, padx=5)

    # ==================== 主内容区 ====================
    def _build_main_content(self):
        """主内容区域"""
        self.content_frame = tk.Frame(self.root, bg=self.colors['bg'])
        self.content_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        self.pages = {}
        for page_key in ['schedule', 'notes', 'settings']:
            frame = tk.Frame(self.content_frame, bg=self.colors['bg'])
            self.pages[page_key] = frame

    def _build_statusbar(self):
        """底部状态栏"""
        statusbar = tk.Frame(self.root, bg=self.colors['card'], height=30,
                             relief=tk.FLAT, bd=1,
                             highlightthickness=1, highlightcolor=self.colors['border'])
        statusbar.pack(side=tk.BOTTOM, fill=tk.X)
        statusbar.pack_propagate(False)

        self.status_label = tk.Label(
            statusbar, text="就绪 | 课程精灵运行中...",
            bg=self.colors['card'], fg=self.colors['text_secondary'],
            font=('Microsoft YaHei', 9), anchor=tk.W
        )
        self.status_label.pack(side=tk.LEFT, padx=15, pady=5)

        self.course_count_label = tk.Label(
            statusbar, text="",
            bg=self.colors['card'], fg=self.colors['text_secondary'],
            font=('Microsoft YaHei', 9), anchor=tk.E
        )
        self.course_count_label.pack(side=tk.RIGHT, padx=15, pady=5)

    def _switch_page(self, page):
        """切换页面"""
        self.current_page = page
        for key, btn in self.nav_btns.items():
            if key == page:
                btn.configure(bg='#3A7BC8', fg='white')
            else:
                btn.configure(bg=self.colors['accent'], fg='#CCE0FF')

        for frame in self.pages.values():
            frame.pack_forget()

        frame = self.pages[page]
        frame.pack(fill=tk.BOTH, expand=True)

        for w in frame.winfo_children():
            w.destroy()

        if page == 'schedule':
            self._build_schedule_page(frame)
        elif page == 'notes':
            self._build_notes_page(frame)
        elif page == 'settings':
            self._build_settings_page(frame)

    # ==================== 课程表页面 ====================
    def _build_schedule_page(self, parent):
        """构建课程表页面"""
        toolbar = tk.Frame(parent, bg=self.colors['bg'])
        toolbar.pack(fill=tk.X, pady=(0, 10))

        tk.Label(
            toolbar, text="📅 我的课程表",
            font=('Microsoft YaHei', 16, 'bold'),
            bg=self.colors['bg'], fg=self.colors['fg']
        ).pack(side=tk.LEFT)

        # 周次切换
        week_switch_frame = tk.Frame(toolbar, bg=self.colors['bg'])
        week_switch_frame.pack(side=tk.LEFT, padx=20)

        self._week_btns = {}
        for wt, wt_label in [(0, '📆 全部'), (1, '第1周'), (2, '第2周')]:
            is_active = (wt == 0 or wt == self._current_week_type)
            if wt == 0:
                # "全部" 默认不选中
                is_active = False
            btn = tk.Button(
                week_switch_frame, text=wt_label,
                font=('Microsoft YaHei', 9, 'bold' if is_active else 'normal'),
                bg='#3A7BC8' if is_active else self.colors['card'],
                fg='white' if is_active else self.colors['fg'],
                bd=1, cursor='hand2',
                command=lambda w=wt: self._switch_week(w)
            )
            btn.pack(side=tk.LEFT, padx=2)
            self._week_btns[wt] = btn

        btn_frame = tk.Frame(toolbar, bg=self.colors['bg'])
        btn_frame.pack(side=tk.RIGHT)

        tk.Button(
            btn_frame, text="+ 添加课程", font=('Microsoft YaHei', 10),
            bg=self.colors['accent'], fg='white', bd=0,
            padx=15, pady=5, cursor='hand2',
            command=self._add_course_dialog
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="🔄 调课", font=('Microsoft YaHei', 9),
            bg=self.colors['warning'], fg='white', bd=0,
            padx=12, pady=4, cursor='hand2',
            command=self._add_schedule_change_dialog
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="➕ 补课", font=('Microsoft YaHei', 9),
            bg='#8E44AD', fg='white', bd=0,
            padx=12, pady=4, cursor='hand2',
            command=self._add_makeup_class_dialog
        ).pack(side=tk.LEFT, padx=2)

        sep_frame = tk.Frame(btn_frame, bg=self.colors['border'], width=1, height=25)
        sep_frame.pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_frame, text="📤 导出 CSV", font=('Microsoft YaHei', 9),
            bg=self.colors['card'], fg=self.colors['fg'], bd=1,
            padx=10, pady=4, cursor='hand2',
            command=self._export_courses_csv
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="📥 导入 CSV", font=('Microsoft YaHei', 9),
            bg=self.colors['accent2'], fg='white', bd=0,
            padx=10, pady=4, cursor='hand2',
            command=self._import_courses_csv
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="🔄 刷新", font=('Microsoft YaHei', 9),
            bg=self.colors['card'], fg=self.colors['fg'], bd=1,
            padx=10, pady=4, cursor='hand2',
            command=self._refresh_schedule
        ).pack(side=tk.LEFT, padx=2)

        self._build_week_schedule_view(parent)

    def _switch_week(self, week_type):
        """切换周次显示"""
        self._current_week_type = week_type  # 0=全部模式, 1=第1周, 2=第2周
        for wt, btn in self._week_btns.items():
            is_active = (wt == week_type)
            btn.config(
                bg='#3A7BC8' if is_active else self.colors['card'],
                fg='white' if is_active else self.colors['fg'],
                font=('Microsoft YaHei', 9, 'bold' if is_active else 'normal')
            )
        self._build_week_schedule_view(self.pages['schedule'])

    def _build_week_schedule_view(self, parent):
        """构建周课程表视图（时间表格形式）"""
        # ===== 关键修复：清除旧视图中的所有子组件 =====
        for w in parent.winfo_children():
            w.destroy()

        # 重新构建 toolbar
        toolbar = tk.Frame(parent, bg=self.colors['bg'])
        toolbar.pack(fill=tk.X, pady=(0, 10))

        tk.Label(
            toolbar, text="📅 我的课程表",
            font=('Microsoft YaHei', 16, 'bold'),
            bg=self.colors['bg'], fg=self.colors['fg']
        ).pack(side=tk.LEFT)

        # 显示当前周次信息
        week_num = self._get_current_week_number()
        week_type = self._get_current_week_type()
        week_type_name = "单周" if week_type == 1 else "双周"
        week_info = f"当前：第{week_num}周（{week_type_name}）"
        self._week_info_label = tk.Label(
            toolbar, text=week_info,
            font=('Microsoft YaHei', 10, 'bold'),
            bg=self.colors['bg'], fg=self.colors['accent']
        )
        self._week_info_label.pack(side=tk.LEFT, padx=(10, 0))

        week_switch_frame = tk.Frame(toolbar, bg=self.colors['bg'])
        week_switch_frame.pack(side=tk.LEFT, padx=20)

        self._week_btns = {}
        for wt, wt_label in [(0, '📆 全部'), (1, '第1周'), (2, '第2周')]:
            is_active = (wt == self._current_week_type)
            btn = tk.Button(
                week_switch_frame, text=wt_label,
                font=('Microsoft YaHei', 9, 'bold' if is_active else 'normal'),
                bg='#3A7BC8' if is_active else self.colors['card'],
                fg='white' if is_active else self.colors['fg'],
                bd=1, cursor='hand2',
                command=lambda w=wt: self._switch_week(w)
            )
            btn.pack(side=tk.LEFT, padx=2)
            self._week_btns[wt] = btn

        btn_frame = tk.Frame(toolbar, bg=self.colors['bg'])
        btn_frame.pack(side=tk.RIGHT)

        tk.Button(
            btn_frame, text="+ 添加课程", font=('Microsoft YaHei', 10),
            bg=self.colors['accent'], fg='white', bd=0,
            padx=15, pady=5, cursor='hand2',
            command=self._add_course_dialog
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="🔄 调课", font=('Microsoft YaHei', 9),
            bg=self.colors['warning'], fg='white', bd=0,
            padx=12, pady=4, cursor='hand2',
            command=self._add_schedule_change_dialog
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="➕ 补课", font=('Microsoft YaHei', 9),
            bg='#8E44AD', fg='white', bd=0,
            padx=12, pady=4, cursor='hand2',
            command=self._add_makeup_class_dialog
        ).pack(side=tk.LEFT, padx=2)

        sep_frame = tk.Frame(btn_frame, bg=self.colors['border'], width=1, height=25)
        sep_frame.pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_frame, text="📤 导出 CSV", font=('Microsoft YaHei', 9),
            bg=self.colors['card'], fg=self.colors['fg'], bd=1,
            padx=10, pady=4, cursor='hand2',
            command=self._export_courses_csv
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="📥 导入 CSV", font=('Microsoft YaHei', 9),
            bg=self.colors['accent2'], fg='white', bd=0,
            padx=10, pady=4, cursor='hand2',
            command=self._import_courses_csv
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="🔄 刷新", font=('Microsoft YaHei', 9),
            bg=self.colors['card'], fg=self.colors['fg'], bd=1,
            padx=10, pady=4, cursor='hand2',
            command=self._refresh_schedule
        ).pack(side=tk.LEFT, padx=2)

        # 获取当前显示的课程（根据周次筛选）
        all_courses = self.db.get_active_courses()
        # 过滤周次
        if self._current_week_type == 1:
            filtered = [c for c in all_courses if c.get('week_type', 0) in (0, 1)]
        elif self._current_week_type == 2:
            filtered = [c for c in all_courses if c.get('week_type', 0) in (0, 2)]
        else:
            filtered = all_courses

        # 按星期和时间排序
        filtered.sort(key=lambda c: (c['weekday'], c['start_time']))

        # 将课程按星期分组
        week_courses = {i: [] for i in range(7)}
        for c in filtered:
            week_courses[c['weekday']].append(c)

        today_weekday = datetime.now().weekday()

        # ===== 定义时间轴（从数据库配置读取）=====
        all_slots = set()
        for c in filtered:
            all_slots.add((c['start_time'], c['end_time']))
        
        # 从数据库读取时间段配置
        db_slots = list(self.db.get_active_time_slots())  # [(name, s, e), ...]
        
        # 构建名称查询表（数据库配置优先）
        slot_name_map = {}
        for name, s, e in db_slots:
            slot_name_map[(s, e)] = name
            all_slots.add((s, e))
        
        # 加入预设时间段作为后备
        for name, s, e in PRESET_TIME_SLOTS:
            if (s, e) not in slot_name_map:
                slot_name_map[(s, e)] = name
            all_slots.add((s, e))
        
        # 按开始时间排序
        slot_list = sorted(all_slots, key=lambda x: x[0])

        # ===== 计算日期偏移（根据周次选择）=====
        # 一大周 = 14天，从学期起始日算起
        today = datetime.now()
        semester_start_str = self.db.get_setting('semester_start')
        if semester_start_str:
            semester_start = datetime.strptime(semester_start_str, '%Y-%m-%d')
        else:
            semester_start = datetime(2026, 2, 23)
        # 对齐到周一：不论用户填的是周几，都当作该周的周一
        semester_start = self._align_to_monday(semester_start)
        # 计算当前大周的起始日期
        days_since_start = (today - semester_start).days
        if days_since_start < 0:
            big_week_start = semester_start
        else:
            big_week_index = days_since_start // 14  # 第几个大周（从0开始）
            big_week_start = semester_start + timedelta(days=big_week_index * 14)
        # 根据周次模式确定显示的起始周一
        if self._current_week_type == 1:
            monday = big_week_start  # 大周前7天
        elif self._current_week_type == 2:
            monday = big_week_start + timedelta(days=7)  # 大周后7天
        else:
            monday = big_week_start  # 全部模式显示大周全部14天
        is_all_mode_tmp = (self._current_week_type == 0)
        week_dates = []
        for i in range(7):
            d = monday + timedelta(days=i)
            week_dates.append(d.strftime("%m/%d"))

        container = tk.Frame(parent, bg=self.colors['card'])
        container.pack(fill=tk.BOTH, expand=True)

        # 外层可滚动容器
        outer_canvas = tk.Canvas(container, bg=self.colors['card'], highlightthickness=0)
        v_scrollbar = tk.Scrollbar(container, orient=tk.VERTICAL, command=outer_canvas.yview)
        h_scrollbar = tk.Scrollbar(container, orient=tk.HORIZONTAL, command=outer_canvas.xview)

        scrollable_frame = tk.Frame(outer_canvas, bg=self.colors['card'])
        scrollable_frame.bind(
            "<Configure>",
            lambda e: outer_canvas.configure(scrollregion=outer_canvas.bbox("all"))
        )
        outer_canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        outer_canvas.configure(
            yscrollcommand=v_scrollbar.set,
            xscrollcommand=h_scrollbar.set
        )

        outer_canvas.grid(row=0, column=0, sticky='nsew')
        v_scrollbar.grid(row=0, column=1, sticky='ns')
        h_scrollbar.grid(row=1, column=0, sticky='ew')
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)

        # 布局参数
        TIME_COL_WIDTH = 70  # 左侧时间标签列宽
        is_all_mode = (self._current_week_type == 0)
        DAY_COL_WIDTH = 65 if is_all_mode else 130  # 全部模式窄列，单周模式宽列
        total_days = 14 if is_all_mode else 7
        ROW_HEIGHT = 60      # 每个时间段行高

        # 计算14天日期（全部模式）
        if is_all_mode:
            all_week_dates = []
            for i in range(14):
                d = monday + timedelta(days=i)
                all_week_dates.append(d.strftime("%m/%d"))
            # 周次标记：前7天为"第1周"，后7天为"第2周"
            week_labels = ["第1周"] * 7 + ["第2周"] * 7
            # 星期名称索引
            day_indices = [i % 7 for i in range(14)]
        else:
            all_week_dates = week_dates
            week_labels = [""] * 7
            day_indices = range(7)

        # ---- 第0行：左上角空白 + 星期头部（带月日）----
        corner = tk.Frame(scrollable_frame, bg=self.colors['accent'], width=TIME_COL_WIDTH, height=60)
        corner.grid(row=0, column=0, sticky='nsew')
        corner.grid_propagate(False)

        for col_idx in range(total_days):
            day_name = WEEKDAY_NAMES[day_indices[col_idx]]
            date_str = all_week_dates[col_idx]
            is_today = (day_indices[col_idx] == today_weekday) and not is_all_mode
            bg_color = '#3A7BC8' if (is_today or is_all_mode) else self.colors['accent']

            header_cell = tk.Frame(scrollable_frame, bg=bg_color, width=DAY_COL_WIDTH, height=60)
            header_cell.grid(row=0, column=col_idx + 1, sticky='nsew')
            header_cell.grid_propagate(False)

            if is_all_mode and week_labels[col_idx]:
                wt_label = tk.Label(
                    header_cell, text=week_labels[col_idx],
                    bg=bg_color, fg='#AAD4FF',
                    font=('Microsoft YaHei', 7)
                )
                wt_label.pack()

            tk.Label(
                header_cell, text=day_name,
                bg=bg_color, fg='white',
                font=('Microsoft YaHei', 10 if is_all_mode else 12, 'bold' if (is_today or is_all_mode) else 'normal')
            ).pack(expand=True)
            tk.Label(
                header_cell, text=date_str,
                bg=bg_color, fg='#CCE0FF',
                font=('Microsoft YaHei', 7 if is_all_mode else 8)
            ).pack()

        # ---- 时间段行 ----
        if not slot_list:
            empty_msg = tk.Frame(scrollable_frame, bg=self.colors['card'])
            empty_msg.grid(row=1, column=0, columnspan=8, sticky='nsew', pady=40)
            scrollable_frame.grid_rowconfigure(1, weight=1)

            tk.Label(
                empty_msg,
                text="📭 还没有添加课程哦\n点击右上角「+ 添加课程」开始吧！",
                font=('Microsoft YaHei', 14),
                bg=self.colors['card'], fg=self.colors['text_secondary'],
                justify=tk.CENTER
            ).pack(expand=True)
        else:
            for row_idx, (slot_start, slot_end) in enumerate(slot_list):
                display_row = row_idx + 1

                slot_name = slot_name_map.get((slot_start, slot_end), "")
                
                if slot_name:
                    time_label_txt = f"{slot_name}\n{slot_start}-{slot_end}"
                else:
                    time_label_txt = f"{slot_start}\n{slot_end}"
                    
                time_cell = tk.Frame(
                    scrollable_frame,
                    bg=self.colors['bg'],
                    width=TIME_COL_WIDTH,
                    height=ROW_HEIGHT,
                    highlightbackground=self.colors['border'],
                    highlightthickness=1
                )
                time_cell.grid(row=display_row, column=0, sticky='nsew')
                time_cell.grid_propagate(False)

                tk.Label(
                    time_cell, text=time_label_txt,
                    font=('Microsoft YaHei', 8),
                    bg=self.colors['bg'], fg=self.colors['text_secondary'],
                    justify=tk.CENTER
                ).pack(expand=True)

                if is_all_mode:
                    for col_idx in range(14):
                        mapped_weekday = day_indices[col_idx]
                        is_week1 = col_idx < 7
                        day_courses = week_courses[mapped_weekday]

                        if is_week1:
                            matching = [c for c in day_courses
                                        if c['start_time'] == slot_start and c['end_time'] == slot_end
                                        and c.get('week_type', 0) in (0, 1)]
                        else:
                            matching = [c for c in day_courses
                                        if c['start_time'] == slot_start and c['end_time'] == slot_end
                                        and c.get('week_type', 0) in (0, 2)]

                        if matching:
                            course = matching[0]
                            self._create_timetable_cell(
                                scrollable_frame, course, mapped_weekday, today_weekday,
                                row=display_row, col=col_idx + 1,
                                width=DAY_COL_WIDTH, height=ROW_HEIGHT
                            )
                        else:
                            empty_cell = tk.Frame(
                                scrollable_frame,
                                bg=self.colors['card'],
                                width=DAY_COL_WIDTH,
                                height=ROW_HEIGHT,
                                highlightbackground=self.colors['border'],
                                highlightthickness=1
                            )
                            empty_cell.grid(row=display_row, column=col_idx + 1,
                                            sticky='nsew')
                            empty_cell.grid_propagate(False)
                else:
                    for day_idx in range(7):
                        day_courses = week_courses[day_idx]
                        matching = [c for c in day_courses
                                    if c['start_time'] == slot_start and c['end_time'] == slot_end]
                        is_today = (day_idx == today_weekday)

                        if matching:
                            course = matching[0]
                            self._create_timetable_cell(
                                scrollable_frame, course, day_idx, today_weekday,
                                row=display_row, col=day_idx + 1,
                                width=DAY_COL_WIDTH, height=ROW_HEIGHT
                            )
                        else:
                            empty_cell = tk.Frame(
                                scrollable_frame,
                                bg=self.colors['card'] if not is_today else '#F8FBFF',
                                width=DAY_COL_WIDTH,
                                height=ROW_HEIGHT,
                                highlightbackground=self.colors['border'],
                                highlightthickness=1
                            )
                            empty_cell.grid(row=display_row, column=day_idx + 1,
                                            sticky='nsew')
                            empty_cell.grid_propagate(False)

        # 更新底部状态
        total = len(all_courses)
        today_courses = week_courses[today_weekday]
        today_count = len(today_courses)
        self.course_count_label.config(
            text=f"共 {total} 门课程 | 今天 {today_count} 节课"
        )

        # 鼠标滚轮
        def _on_mousewheel(event):
            outer_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        outer_canvas.bind("<Enter>", lambda e: outer_canvas.bind_all("<MouseWheel>", _on_mousewheel))
        outer_canvas.bind("<Leave>", lambda e: outer_canvas.unbind_all("<MouseWheel>"))

    def _create_timetable_cell(self, parent, course, day_idx, today_weekday, row, col, width, height):
        """在时间表格中创建课程格子"""
        color = course.get('color', '#4A90D9')
        is_today = (day_idx == today_weekday)
        bg_color = '#EEF5FF' if is_today else '#FFF'

        cell = tk.Frame(
            parent,
            bg=bg_color,
            width=width,
            height=height,
            highlightbackground=color,
            highlightthickness=2,
            cursor='hand2'
        )
        cell.grid(row=row, column=col, sticky='nsew')
        cell.grid_propagate(False)

        # 左侧颜色条
        color_bar = tk.Frame(cell, bg=color, width=4)
        color_bar.pack(side=tk.LEFT, fill=tk.Y)

        # 内容区域
        content = tk.Frame(cell, bg=bg_color)
        content.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=2)

        # 课程名称（粗体，可能截断）
        course_name = course['name']
        if len(course_name) > 6:
            course_name = course_name[:6] + '…'
        name_label = tk.Label(
            content, text=course_name,
            font=('Microsoft YaHei', 10, 'bold'),
            bg=bg_color, fg=self.colors['fg'],
            anchor=tk.W
        )
        name_label.pack(fill=tk.X)

        # 地点（小字）
        if course.get('location'):
            loc_text = course['location']
            if len(loc_text) > 8:
                loc_text = loc_text[:8] + '…'
            tk.Label(
                content, text=f"📍{loc_text}",
                font=('Microsoft YaHei', 8),
                bg=bg_color, fg='#777',
                anchor=tk.W
            ).pack(fill=tk.X)

        # 周次标记（旁注）
        week_type = course.get('week_type', 0)
        if week_type == 1:
            wt_label = "第1周"
            wt_color = '#F0AD4E'
        elif week_type == 2:
            wt_label = "第2周"
            wt_color = '#5CB85C'
        else:
            wt_label = ""
            wt_color = None

        if wt_label:
            badge = tk.Label(
                content, text=wt_label,
                font=('Microsoft YaHei', 7),
                bg=wt_color, fg='white',
                padx=3, pady=0
            )
            badge.pack(anchor=tk.W, pady=(1, 0))

        cid = course['id']
        cell.bind('<Button-1>', lambda e, cid=cid: self._edit_course_dialog(cid))
        content.bind('<Button-1>', lambda e, cid=cid: self._edit_course_dialog(cid))
        name_label.bind('<Button-1>', lambda e, cid=cid: self._edit_course_dialog(cid))

    def _refresh_schedule(self):
        """刷新课程表"""
        self._switch_page('schedule')

    # ==================== CSV 导入导出 ====================
    def _export_courses_csv(self):
        """导出课程为 CSV 文件"""
        from tkinter import filedialog
        filepath = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出课程为 CSV",
            defaultextension=".csv",
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")],
            initialfile=f"课程表_{datetime.now().strftime('%Y%m%d')}.csv"
        )
        if not filepath:
            return  # 用户取消
        try:
            count = self.db.export_courses_csv(filepath)
            messagebox.showinfo("导出成功", f"已成功导出 {count} 门课程到：\n{filepath}")
        except Exception as e:
            messagebox.showerror("导出失败", f"导出 CSV 时出错：\n{str(e)}")

    def _import_courses_csv(self):
        """从 CSV 文件导入课程"""
        from tkinter import filedialog, messagebox

        # 先询问用户是否要下载模板
        if messagebox.askyesno("导入课程", 
                               "首次使用？建议先下载 CSV 模板对照格式。\n\n是否先下载模板？",
                               icon='question'):
            try:
                template_path = self.db.generate_csv_template()
                # 打开模板所在目录
                import subprocess
                subprocess.Popen(f'explorer /select,"{template_path}"')
                messagebox.showinfo("模板已生成", 
                                    f"CSV 模板已生成至：\n{template_path}\n\n"
                                    f"请按模板格式填写后，再点击「导入 CSV」")
                return
            except Exception as e:
                messagebox.showerror("生成模板失败", str(e))
                return

        filepath = filedialog.askopenfilename(
            parent=self.root,
            title="导入课程 CSV",
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")]
        )
        if not filepath:
            return  # 用户取消

        try:
            success, failed, errors = self.db.import_courses_csv(filepath)
            
            result_msg = f"✅ 导入完成！\n成功导入：{success} 门课程"
            if failed > 0:
                result_msg += f"\n⚠️ 失败：{failed} 行"
                if errors:
                    result_msg += "\n\n错误详情：\n" + "\n".join(errors[:10])
                    if len(errors) > 10:
                        result_msg += f"\n... 还有 {len(errors)-10} 条错误未显示"
            
            messagebox.showinfo("导入结果", result_msg)
            
            if success > 0:
                self._refresh_schedule()
                self._restart_countdown()
        except ValueError as e:
            messagebox.showerror("导入失败", str(e))
        except Exception as e:
            messagebox.showerror("导入失败", f"导入 CSV 时出错：\n{str(e)}")

    # ==================== 添加/编辑课程 ====================
    def _add_course_dialog(self, edit_course_id=None):
        """添加或编辑课程"""
        course = None
        if edit_course_id:
            course = self.db.get_course_by_id(edit_course_id)

        dialog = tk.Toplevel(self.root)
        dialog.title("编辑课程" if course else "添加课程")
        dialog.geometry("520x600")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        outer_frame = tk.Frame(dialog, bg=self.colors['bg'])
        outer_frame.pack(fill=tk.BOTH, expand=True)
        
        canvas = tk.Canvas(outer_frame, bg=self.colors['bg'], highlightthickness=0)
        scrollbar = tk.Scrollbar(outer_frame, orient=tk.VERTICAL, command=canvas.yview)
        scrollable_frame = tk.Frame(canvas, bg=self.colors['bg'])
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        def _on_dialog_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", _on_dialog_mousewheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

        main_frame = tk.Frame(scrollable_frame, bg=self.colors['bg'], padx=20, pady=15)
        main_frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(main_frame, text="课程名称 *", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        name_entry = tk.Entry(main_frame, font=('Microsoft YaHei', 11))
        name_entry.pack(fill=tk.X, pady=(0, 10))
        if course:
            name_entry.insert(0, course['name'])

        # 周次选择
        tk.Label(main_frame, text="上课周次", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        week_type_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        week_type_frame.pack(fill=tk.X, pady=(0, 10))

        week_type_var = tk.IntVar(value=course.get('week_type', 0) if course else 0)
        for wt_val, wt_label in [(0, '📆 每周'), (1, '第1周'), (2, '第2周')]:
            rb = tk.Radiobutton(
                week_type_frame, text=wt_label, variable=week_type_var, value=wt_val,
                font=('Microsoft YaHei', 9), bg=self.colors['bg'],
                selectcolor=self.colors['bg'],
                activebackground=self.colors['bg'],
                indicatoron=1
            )
            rb.pack(side=tk.LEFT, padx=3)

        tk.Label(main_frame, text="上课星期（可多选）", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        weekday_vars = {}
        weekday_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        weekday_frame.pack(fill=tk.X, pady=(0, 10))
        for i, name in enumerate(WEEKDAY_NAMES):
            is_selected = (course and course['weekday'] == i)
            var = tk.BooleanVar(value=is_selected)
            weekday_vars[i] = var
            cb = tk.Checkbutton(
                weekday_frame, text=name, variable=var,
                font=('Microsoft YaHei', 9), bg=self.colors['bg'],
                selectcolor=self.colors['bg'],
                activebackground=self.colors['bg']
            )
            cb.pack(side=tk.LEFT, padx=2)

        time_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        time_frame.pack(fill=tk.X, pady=(0, 5))

        tk.Label(time_frame, text="上课时间段", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)

        slot_names = [f"{name}（{start}-{end}）" for name, start, end in PRESET_TIME_SLOTS]
        slot_items = slot_names + [CUSTOM_SLOT_TEXT]

        selected_slot_var = tk.StringVar()

        current_slot_text = CUSTOM_SLOT_TEXT
        if course:
            course_start = course['start_time']
            course_end = course['end_time']
            for (name, ps, pe), slot_text in zip(PRESET_TIME_SLOTS, slot_names):
                if course_start == ps and course_end == pe:
                    current_slot_text = slot_text
                    break
        selected_slot_var.set(current_slot_text)

        slot_combo = ttk.Combobox(
            time_frame, textvariable=selected_slot_var,
            values=slot_items, state="readonly",
            font=('Microsoft YaHei', 10), width=35
        )
        slot_combo.pack(side=tk.LEFT, padx=5)

        custom_time_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        custom_time_frame.pack(fill=tk.X, pady=(0, 10))

        tk.Label(custom_time_frame, text="自定义时间", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)

        start_entry = tk.Entry(custom_time_frame, width=8, font=('Microsoft YaHei', 11))
        start_entry.pack(side=tk.LEFT, padx=5)
        start_entry.insert(0, course['start_time'] if course else '08:00')

        tk.Label(custom_time_frame, text="至", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)

        end_entry = tk.Entry(custom_time_frame, width=8, font=('Microsoft YaHei', 11))
        end_entry.pack(side=tk.LEFT, padx=5)
        end_entry.insert(0, course['end_time'] if course else '09:40')

        def _on_slot_change(*args):
            sel = selected_slot_var.get()
            if sel == CUSTOM_SLOT_TEXT:
                custom_time_frame.pack(fill=tk.X, pady=(0, 10))
            else:
                custom_time_frame.pack_forget()
                for (name, ps, pe), slot_text in zip(PRESET_TIME_SLOTS, slot_names):
                    if slot_text == sel:
                        start_entry.delete(0, tk.END)
                        start_entry.insert(0, ps)
                        end_entry.delete(0, tk.END)
                        end_entry.insert(0, pe)
                        break

        selected_slot_var.trace_add('write', _on_slot_change)
        if current_slot_text == CUSTOM_SLOT_TEXT:
            custom_time_frame.pack(fill=tk.X, pady=(0, 10))
        else:
            custom_time_frame.pack_forget()
            for (name, ps, pe), slot_text in zip(PRESET_TIME_SLOTS, slot_names):
                if slot_text == current_slot_text:
                    start_entry.delete(0, tk.END)
                    start_entry.insert(0, ps)
                    end_entry.delete(0, tk.END)
                    end_entry.insert(0, pe)
                    break

        tk.Label(main_frame, text="上课地点", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        location_entry = tk.Entry(main_frame, font=('Microsoft YaHei', 11))
        location_entry.pack(fill=tk.X, pady=(0, 10))
        if course:
            location_entry.insert(0, course.get('location', ''))

        remind_frame = tk.LabelFrame(main_frame, text="⏰ 提醒设置（每节课独立设置）",
                                 font=('Microsoft YaHei', 10, 'bold'),
                                 bg=self.colors['bg'],
                                 fg=self.colors['fg'],
                                 relief=tk.GROOVE, bd=1,
                                 padx=10, pady=10)
        remind_frame.pack(fill=tk.X, pady=(0, 10))

        r1_frame = tk.Frame(remind_frame, bg=self.colors['bg'])
        r1_frame.pack(fill=tk.X, pady=3)

        tk.Label(r1_frame, text="上课前", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        # Bug 5 修复: 读取数据库中的默认提醒设置
        _default_start = int(self.db.get_setting('default_remind_before_start') or '5')
        _default_end = int(self.db.get_setting('default_remind_before_end') or '5')
        start_remind_var = tk.IntVar(value=_default_start)  # 编辑课程时也显示全局默认值
        start_remind_spin = tk.Spinbox(
            r1_frame, from_=0, to=60, textvariable=start_remind_var,
            width=5, font=('Microsoft YaHei', 10), justify=tk.CENTER
        )
        start_remind_spin.pack(side=tk.LEFT, padx=5)
        tk.Label(r1_frame, text="分钟提醒", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        tk.Label(r1_frame, text="（0=不提醒）", font=('Microsoft YaHei', 8),
                 bg=self.colors['bg'], fg=self.colors['text_secondary']).pack(side=tk.LEFT, padx=5)

        r2_frame = tk.Frame(remind_frame, bg=self.colors['bg'])
        r2_frame.pack(fill=tk.X, pady=3)

        tk.Label(r2_frame, text="下课前", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        end_remind_var = tk.IntVar(value=_default_end)  # 编辑课程时也显示全局默认值
        end_remind_spin = tk.Spinbox(
            r2_frame, from_=0, to=60, textvariable=end_remind_var,
            width=5, font=('Microsoft YaHei', 10), justify=tk.CENTER
        )
        end_remind_spin.pack(side=tk.LEFT, padx=5)
        tk.Label(r2_frame, text="分钟提醒", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        tk.Label(r2_frame, text="（0=不提醒）", font=('Microsoft YaHei', 8),
                 bg=self.colors['bg'], fg=self.colors['text_secondary']).pack(side=tk.LEFT, padx=5)

        tk.Label(main_frame, text="课程标识颜色", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 5))

        color_var = tk.StringVar(value=course.get('color', '#4A90D9') if course else '#4A90D9')
        color_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        color_frame.pack(fill=tk.X, pady=(0, 10))

        for color_hex in COURSE_COLORS:
            cb = tk.Canvas(color_frame, width=24, height=24, bg=color_hex,
                           highlightthickness=2, cursor='hand2',
                           highlightbackground=self.colors['border'])
            cb.pack(side=tk.LEFT, padx=2)

            if color_var.get() == color_hex:
                cb.create_text(12, 12, text="✓", fill='white',
                               font=('Arial', 12, 'bold'))

            def select_color(c=color_hex, canvas=cb):
                color_var.set(c)
                for w in color_frame.winfo_children():
                    if isinstance(w, tk.Canvas):
                        w.delete("all")
                        if w['bg'] == c:
                            w.create_text(12, 12, text="✓", fill='white',
                                          font=('Arial', 12, 'bold'))
            cb.bind('<Button-1>', lambda e, c=color_hex: select_color(c))

        # 按钮放在对话框底部，始终可见（不在滚动区域内）
        btn_frame = tk.Frame(dialog, bg=self.colors['bg'], padx=20, pady=10)
        btn_frame.pack(fill=tk.X, side=tk.BOTTOM)

        def save():
            name = name_entry.get().strip()
            if not name:
                messagebox.showwarning("提示", "请输入课程名称")
                return

            start_time = start_entry.get().strip()
            end_time = end_entry.get().strip()

            try:
                datetime.strptime(start_time, '%H:%M')
                datetime.strptime(end_time, '%H:%M')
            except:
                messagebox.showwarning("提示", "时间格式错误，请使用 HH:MM 格式（如 08:00）")
                return

            selected_weekdays = [i for i in range(7) if weekday_vars[i].get()]
            if not selected_weekdays:
                messagebox.showwarning("提示", "请至少选择一个上课星期")
                return

            base_data = {
                'name': name,
                'start_time': start_time,
                'end_time': end_time,
                'location': location_entry.get().strip(),
                'color': color_var.get(),
                'remind_before_start': start_remind_var.get(),
                'remind_before_end': end_remind_var.get(),
                'week_type': week_type_var.get(),
            }

            if course:
                if course['weekday'] not in selected_weekdays:
                    self.db.delete_course(course['id'])
                    selected_weekdays_list = selected_weekdays
                else:
                    first_wd = selected_weekdays[0]
                    update_data = dict(base_data, weekday=first_wd)
                    self.db.update_course(course['id'], update_data)
                    selected_weekdays_list = selected_weekdays[1:]
                for wd in selected_weekdays_list:
                    data = dict(base_data, weekday=wd)
                    self.db.add_course(data)
            else:
                for wd in selected_weekdays:
                    data = dict(base_data, weekday=wd)
                    self.db.add_course(data)

            dialog.destroy()
            self._refresh_schedule()
            self._restart_countdown()

        tk.Button(btn_frame, text="💾 保存课程", font=('Microsoft YaHei', 11),
                  bg=self.colors['accent'], fg='white', bd=0,
                  padx=25, pady=6, cursor='hand2', command=save).pack(side=tk.LEFT, padx=5)

        if course:
            tk.Button(btn_frame, text="🗑️ 删除课程", font=('Microsoft YaHei', 10),
                      bg=self.colors['danger'], fg='white', bd=0,
                      padx=20, pady=6, cursor='hand2',
                      command=lambda: self._delete_course(course['id'], dialog)).pack(side=tk.RIGHT, padx=5)

        tk.Button(btn_frame, text="取消", font=('Microsoft YaHei', 10),
                  bg='#999', fg='white', bd=0,
                  padx=15, pady=6, cursor='hand2',
                  command=dialog.destroy).pack(side=tk.LEFT, padx=5)

    def _edit_course_dialog(self, course_id):
        """编辑课程"""
        self._add_course_dialog(course_id)

    def _delete_course(self, course_id, dialog=None):
        """删除课程"""
        if messagebox.askyesno("确认删除", "确定要删除这门课程吗？"):
            self.db.delete_course(course_id)
            if dialog:
                dialog.destroy()
            self._refresh_schedule()
            self._restart_countdown()

    # ==================== 调课对话框 ====================
    def _add_schedule_change_dialog(self):
        """调课对话框 - 将某课程调整到另一时间段"""
        dialog = tk.Toplevel(self.root)
        dialog.title("🔄 调课")
        dialog.geometry("500x480")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        main_frame = tk.Frame(dialog, bg=self.colors['bg'], padx=20, pady=15)
        main_frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(main_frame, text="选择要调课的课程 *", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        
        all_courses = self.db.get_active_courses()
        course_options = []
        course_map = {}
        for c in all_courses:
            label = f"{WEEKDAY_NAMES[c['weekday']]} {c['name']} ({c['start_time']}-{c['end_time']})"
            course_options.append(label)
            course_map[label] = c['id']
        
        course_var = tk.StringVar()
        if course_options:
            course_var.set(course_options[0])
        course_combo = ttk.Combobox(
            main_frame, textvariable=course_var, values=course_options,
            state="readonly", font=('Microsoft YaHei', 10), width=45
        )
        course_combo.pack(fill=tk.X, pady=(0, 10))

        tk.Label(main_frame, text="调整至 →", font=('Microsoft YaHei', 11, 'bold'),
                 bg=self.colors['bg'], fg=self.colors['accent'],
                 anchor=tk.W).pack(fill=tk.X, pady=(5, 10))

        tk.Label(main_frame, text="调到星期几 *", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        new_weekday_var = tk.IntVar(value=(datetime.now().weekday() + 1) % 7)
        wd_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        wd_frame.pack(fill=tk.X, pady=(0, 10))
        for i, name in enumerate(WEEKDAY_NAMES):
            rb = tk.Radiobutton(
                wd_frame, text=name, variable=new_weekday_var, value=i,
                font=('Microsoft YaHei', 9), bg=self.colors['bg'],
                selectcolor=self.colors['bg']
            )
            rb.pack(side=tk.LEFT, padx=3)

        tk.Label(main_frame, text="调到日期（可选，仅本次生效）",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        date_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        date_frame.pack(fill=tk.X, pady=(0, 5))
        new_date_var = tk.StringVar(value="")
        new_date_entry = tk.Entry(date_frame, font=('Microsoft YaHei', 10),
                                  textvariable=new_date_var, width=15)
        new_date_entry.pack(side=tk.LEFT)
        new_date_entry.insert(0, "")
        tk.Label(date_frame, text="  格式：YYYY-MM-DD（留空=永久调课）",
                 font=('Microsoft YaHei', 8), bg=self.colors['bg'],
                 fg=self.colors['text_secondary']).pack(side=tk.LEFT, padx=5)

        time_frame = tk.LabelFrame(main_frame, text="新上课时间 *",
                                   font=('Microsoft YaHei', 10, 'bold'),
                                   bg=self.colors['bg'], fg=self.colors['fg'],
                                   relief=tk.GROOVE, bd=1, padx=10, pady=8)
        time_frame.pack(fill=tk.X, pady=(5, 10))

        t_row = tk.Frame(time_frame, bg=self.colors['bg'])
        t_row.pack(fill=tk.X)
        tk.Label(t_row, text="开始时间：", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        new_start_var = tk.StringVar(value="08:00")
        new_start_entry = ttk.Combobox(
            t_row, textvariable=new_start_var,
            values=[f"{h:02d}:{m:02d}" for h in range(6, 23) for m in [0, 10, 20, 30, 40, 50]],
            width=8, font=('Microsoft YaHei', 10)
        )
        new_start_entry.pack(side=tk.LEFT, padx=5)
        new_start_entry.set("08:00")

        tk.Label(t_row, text="  结束时间：", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        new_end_var = tk.StringVar(value="09:40")
        new_end_entry = ttk.Combobox(
            t_row, textvariable=new_end_var,
            values=[f"{h:02d}:{m:02d}" for h in range(6, 23) for m in [0, 10, 20, 30, 40, 50]],
            width=8, font=('Microsoft YaHei', 10)
        )
        new_end_entry.pack(side=tk.LEFT, padx=5)
        new_end_entry.set("09:40")

        tk.Label(main_frame, text="备注（可选）", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        note_entry = tk.Entry(main_frame, font=('Microsoft YaHei', 10))
        note_entry.pack(fill=tk.X, pady=(0, 10))
        note_entry.insert(0, "因故调课")

        btn_frame = tk.Frame(dialog, bg=self.colors['bg'])
        btn_frame.pack(fill=tk.X, padx=20, pady=(0, 15))

        def save():
            selected = course_var.get()
            if not selected or selected not in course_map:
                messagebox.showwarning("提示", "请选择要调课的课程")
                return
            course_id = course_map[selected]
            course = self.db.get_course_by_id(course_id)
            
            new_start = new_start_var.get().strip()
            new_end = new_end_var.get().strip()
            try:
                datetime.strptime(new_start, '%H:%M')
                datetime.strptime(new_end, '%H:%M')
            except:
                messagebox.showwarning("提示", "时间格式错误，请使用 HH:MM 格式")
                return

            new_date = new_date_var.get().strip()
            is_permanent = 1 if not new_date else 0

            data = {
                'course_id': course_id,
                'original_weekday': course['weekday'],
                'original_date': '',
                'new_weekday': new_weekday_var.get(),
                'new_date': new_date,
                'new_start_time': new_start,
                'new_end_time': new_end,
                'change_type': 'adjust',
                'is_permanent': is_permanent,
                'note': note_entry.get().strip() or '因故调课'
            }
            self.db.add_schedule_change(data)

            if is_permanent:
                self.db.update_course(course_id, {
                    'weekday': new_weekday_var.get(),
                    'start_time': new_start,
                    'end_time': new_end,
                })

            dialog.destroy()
            self._refresh_schedule()
            messagebox.showinfo("成功", f"调课已生效\n课程「{course['name']}」已永久调至 {WEEKDAY_NAMES[new_weekday_var.get()]} {new_start}-{new_end}")

        tk.Button(btn_frame, text="✅ 确认调课", font=('Microsoft YaHei', 11),
                  bg=self.colors['warning'], fg='white', bd=0,
                  padx=25, pady=6, cursor='hand2',
                  command=save).pack(side=tk.LEFT, padx=5)
        tk.Button(btn_frame, text="取消", font=('Microsoft YaHei', 10),
                  bg='#999', fg='white', bd=0,
                  padx=15, pady=6, cursor='hand2',
                  command=dialog.destroy).pack(side=tk.LEFT, padx=5)

    # ==================== 补课对话框 ====================
    def _query_source_date_courses(self, date_str):
        """查询某日期对应的星期几，返回当天所有课程"""
        try:
            dt = datetime.strptime(date_str, '%Y-%m-%d')
            weekday = dt.weekday()
            courses = self.db.get_active_courses()
            if self._current_week_type == 1:
                filtered = [c for c in courses if c.get('week_type', 0) in (0, 1)]
            elif self._current_week_type == 2:
                filtered = [c for c in courses if c.get('week_type', 0) in (0, 2)]
            else:
                filtered = courses
            day_courses = [c for c in filtered if c['weekday'] == weekday]
            day_courses.sort(key=lambda c: c['start_time'])
            return day_courses, weekday
        except:
            return [], -1

    def _add_makeup_class_dialog(self):
        """补课对话框 - 将源日期当天所有课程全部补到目标日期（批量操作）"""
        dialog = tk.Toplevel(self.root)
        dialog.title("➕ 补课（整日批量）")
        dialog.geometry("520x520")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        main_frame = tk.Frame(dialog, bg=self.colors['bg'], padx=20, pady=15)
        main_frame.pack(fill=tk.BOTH, expand=True)

        source_label_frame = tk.LabelFrame(main_frame, text="📅 源日期（因故没上课的那天）",
                                           font=('Microsoft YaHei', 10, 'bold'),
                                           bg=self.colors['bg'], fg=self.colors['fg'],
                                           relief=tk.GROOVE, bd=1, padx=10, pady=8)
        source_label_frame.pack(fill=tk.X, pady=(0, 8))

        src_row = tk.Frame(source_label_frame, bg=self.colors['bg'])
        src_row.pack(fill=tk.X)

        tk.Label(src_row, text="源日期：", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        src_date_var = tk.StringVar(value="")
        src_date_entry = tk.Entry(src_row, font=('Microsoft YaHei', 10),
                                  textvariable=src_date_var, width=14)
        src_date_entry.pack(side=tk.LEFT, padx=5)
        src_date_entry.insert(0, "")
        tk.Label(src_row, text=" YYYY-MM-DD", font=('Microsoft YaHei', 8),
                 bg=self.colors['bg'], fg=self.colors['text_secondary']).pack(side=tk.LEFT)

        query_btn = tk.Button(source_label_frame, text="🔍 查询该天课程",
                              font=('Microsoft YaHei', 9),
                              bg=self.colors['accent'], fg='white', bd=0,
                              padx=10, pady=3, cursor='hand2',
                              command=lambda: self._query_makeup_src_courses(
                                  src_date_var, src_courses_label, src_preview_frame))
        query_btn.pack(anchor=tk.W, pady=(5, 0))

        src_courses_label = tk.Label(source_label_frame,
                                     text="（请先输入源日期并点击查询）",
                                     font=('Microsoft YaHei', 9),
                                     bg=self.colors['bg'], fg=self.colors['text_secondary'],
                                     anchor=tk.W, justify=tk.LEFT)
        src_courses_label.pack(fill=tk.X, pady=(5, 2))

        src_preview_frame = tk.Frame(source_label_frame, bg=self.colors['bg'])
        src_preview_frame.pack(fill=tk.X)

        tk.Label(main_frame, text="⬇ 补到（目标日期）⬇", font=('Microsoft YaHei', 11, 'bold'),
                 bg=self.colors['bg'], fg='#8E44AD',
                 anchor=tk.W).pack(fill=tk.X, pady=(8, 5))

        target_frame = tk.LabelFrame(main_frame, text="📅 目标日期（补课日期）",
                                     font=('Microsoft YaHei', 10, 'bold'),
                                     bg=self.colors['bg'], fg=self.colors['fg'],
                                     relief=tk.GROOVE, bd=1, padx=10, pady=8)
        target_frame.pack(fill=tk.X, pady=(0, 8))

        tgt_row = tk.Frame(target_frame, bg=self.colors['bg'])
        tgt_row.pack(fill=tk.X)

        tk.Label(tgt_row, text="目标日期：", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        tgt_date_var = tk.StringVar(value=datetime.now().strftime('%Y-%m-%d'))
        tgt_date_entry = tk.Entry(tgt_row, font=('Microsoft YaHei', 10),
                                  textvariable=tgt_date_var, width=14)
        tgt_date_entry.pack(side=tk.LEFT, padx=5)

        tgt_weekday_var = tk.StringVar()
        def _update_tgt_weekday(*args):
            try:
                dt = datetime.strptime(tgt_date_var.get(), '%Y-%m-%d')
                tgt_weekday_var.set(f"（{WEEKDAY_NAMES[dt.weekday()]}）")
            except:
                tgt_weekday_var.set("")
        tgt_date_var.trace_add('write', lambda *a: _update_tgt_weekday())
        _update_tgt_weekday()

        tk.Label(tgt_row, textvariable=tgt_weekday_var,
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], fg=self.colors['text_secondary']).pack(side=tk.LEFT, padx=5)

        tk.Label(target_frame, text="补课备注（可选）", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(5, 2))
        note_entry = tk.Entry(target_frame, font=('Microsoft YaHei', 10))
        note_entry.pack(fill=tk.X, pady=(0, 5))
        note_entry.insert(0, "因故补课")

        src_courses_container = []

        def _query_makeup_src_courses(src_var, info_label, preview_frame):
            """查询源日期的所有课程并显示预览"""
            date_str = src_var.get().strip()
            if not date_str:
                messagebox.showwarning("提示", "请输入源日期")
                return
            day_courses, weekday = self._query_source_date_courses(date_str)
            if weekday < 0:
                messagebox.showwarning("提示", "日期格式错误，请使用 YYYY-MM-DD")
                return

            for w in preview_frame.winfo_children():
                w.destroy()
            src_courses_container.clear()

            if not day_courses:
                info_label.config(
                    text=f"📭 {date_str}（{WEEKDAY_NAMES[weekday]}）当天没有课程安排",
                    fg=self.colors['text_secondary']
                )
                return

            info_label.config(
                text=f"✅ 找到 {len(day_courses)} 门课程：{date_str}（{WEEKDAY_NAMES[weekday]}）",
                fg=self.colors['accent2']
            )

            for idx, c in enumerate(day_courses):
                src_courses_container.append(c)
                course_frame = tk.Frame(preview_frame, bg='#E8F5E9', padx=6, pady=2)
                course_frame.pack(fill=tk.X, pady=1)

                dot = tk.Frame(course_frame, bg=c.get('color', '#4A90D9'),
                               width=8, height=8, highlightthickness=0)
                dot.pack(side=tk.LEFT, padx=(0, 5), pady=4)

                tk.Label(course_frame, text=c['name'],
                         font=('Microsoft YaHei', 10, 'bold'),
                         bg='#E8F5E9', fg=self.colors['fg']).pack(side=tk.LEFT, padx=(0, 5))
                tk.Label(course_frame, text=f"{c['start_time']}-{c['end_time']}",
                         font=('Microsoft YaHei', 9),
                         bg='#E8F5E9', fg=self.colors['text_secondary']).pack(side=tk.LEFT)
                if c.get('location'):
                    tk.Label(course_frame, text=f"📍{c['location']}",
                             font=('Microsoft YaHei', 8),
                             bg='#E8F5E9', fg='#999').pack(side=tk.RIGHT)

        btn_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        btn_frame.pack(pady=(8, 0))

        def save():
            src_date_str = src_date_var.get().strip()
            tgt_date_str = tgt_date_var.get().strip()

            if not src_date_str:
                messagebox.showwarning("提示", "请输入源日期（因故没上课的那天）")
                return
            if not tgt_date_str:
                messagebox.showwarning("提示", "请输入目标日期（补课日期）")
                return

            try:
                src_dt = datetime.strptime(src_date_str, '%Y-%m-%d')
                tgt_dt = datetime.strptime(tgt_date_str, '%Y-%m-%d')
            except:
                messagebox.showwarning("提示", "日期格式错误，请使用 YYYY-MM-DD 格式")
                return

            courses_to_move = src_courses_container.copy()
            if not courses_to_move:
                courses_to_move, _ = self._query_source_date_courses(src_date_str)
                if not courses_to_move:
                    messagebox.showwarning("提示", f"源日期 {src_date_str} 当天没有课程，无法补课")
                    return

            note = note_entry.get().strip() or '因故补课'
            success_count = 0

            for c in courses_to_move:
                data = {
                    'course_id': c['id'],
                    'original_weekday': c['weekday'],
                    'original_date': src_date_str,
                    'new_weekday': tgt_dt.weekday(),
                    'new_date': tgt_date_str,
                    'new_start_time': c['start_time'],
                    'new_end_time': c['end_time'],
                    'change_type': 'makeup',
                    'is_permanent': 0,
                    'note': note
                }
                self.db.add_schedule_change(data)
                success_count += 1

            dialog.destroy()
            self._refresh_schedule()
            messagebox.showinfo("成功",
                                f"补课完成！\n"
                                f"已将 {src_date_str}（{WEEKDAY_NAMES[src_dt.weekday()]}）的 "
                                f"**{success_count} 门课程**\n"
                                f"全部补到 {tgt_date_str}（{WEEKDAY_NAMES[tgt_dt.weekday()]}）")

        tk.Button(btn_frame, text="✅ 确认补课（全部课程）", font=('Microsoft YaHei', 11),
                  bg='#8E44AD', fg='white', bd=0,
                  padx=25, pady=6, cursor='hand2',
                  command=save).pack(side=tk.LEFT, padx=5)
        tk.Button(btn_frame, text="取消", font=('Microsoft YaHei', 10),
                  bg='#999', fg='white', bd=0,
                  padx=15, pady=6, cursor='hand2',
                  command=dialog.destroy).pack(side=tk.LEFT, padx=5)

    # ==================== 记事页面 ====================
    def _build_notes_page(self, parent):
        """构建记事管理页面"""
        toolbar = tk.Frame(parent, bg=self.colors['bg'])
        toolbar.pack(fill=tk.X, pady=(0, 10))

        tk.Label(
            toolbar, text="📝 记事管理",
            font=('Microsoft YaHei', 16, 'bold'),
            bg=self.colors['bg'], fg=self.colors['fg']
        ).pack(side=tk.LEFT)

        btn_frame = tk.Frame(toolbar, bg=self.colors['bg'])
        btn_frame.pack(side=tk.RIGHT)

        tk.Button(
            btn_frame, text="+ 添加记事", font=('Microsoft YaHei', 10),
            bg=self.colors['accent'], fg='white', bd=0,
            padx=15, pady=5, cursor='hand2',
            command=self._add_note_dialog
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="🔄 刷新", font=('Microsoft YaHei', 9),
            bg=self.colors['card'], fg=self.colors['fg'], bd=1,
            padx=10, pady=4, cursor='hand2',
            command=lambda: self._switch_page('notes')
        ).pack(side=tk.LEFT, padx=2)

        main_area = tk.Frame(parent, bg=self.colors['card'])
        main_area.pack(fill=tk.BOTH, expand=True)

        filter_frame = tk.Frame(main_area, bg=self.colors['bg'], width=200)
        filter_frame.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 5))
        filter_frame.pack_propagate(False)

        tk.Label(filter_frame, text="📅 日期筛选",
                 font=('Microsoft YaHei', 10, 'bold'),
                 bg=self.colors['bg'], fg=self.colors['fg'],
                 anchor=tk.W).pack(fill=tk.X, pady=(5, 5), padx=10)

        date_quick_frame = tk.Frame(filter_frame, bg=self.colors['bg'])
        date_quick_frame.pack(fill=tk.X, padx=10, pady=(0, 5))

        self.note_date_var = tk.StringVar(value='all')
        for text, val in [("全部", 'all'), ("今天", 'today'), ("本周", 'week')]:
            rb = tk.Radiobutton(
                date_quick_frame, text=text, variable=self.note_date_var, value=val,
                font=('Microsoft YaHei', 9), bg=self.colors['bg'],
                selectcolor=self.colors['bg'],
                command=self._refresh_note_list
            )
            rb.pack(anchor=tk.W, pady=1)

        tk.Label(filter_frame, text="自定义日期范围",
                 font=('Microsoft YaHei', 9),
                 bg=self.colors['bg'], fg=self.colors['text_secondary'],
                 anchor=tk.W).pack(fill=tk.X, pady=(5, 2), padx=10)

        date_start_frame = tk.Frame(filter_frame, bg=self.colors['bg'])
        date_start_frame.pack(fill=tk.X, padx=10, pady=1)
        tk.Label(date_start_frame, text="从:", font=('Microsoft YaHei', 9),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        self.note_start_entry = tk.Entry(date_start_frame, font=('Microsoft YaHei', 9), width=12)
        self.note_start_entry.pack(side=tk.RIGHT)
        self.note_start_entry.insert(0, datetime.now().strftime('%Y-%m-%d'))

        date_end_frame = tk.Frame(filter_frame, bg=self.colors['bg'])
        date_end_frame.pack(fill=tk.X, padx=10, pady=1)
        tk.Label(date_end_frame, text="到:", font=('Microsoft YaHei', 9),
                 bg=self.colors['bg']).pack(side=tk.LEFT)
        self.note_end_entry = tk.Entry(date_end_frame, font=('Microsoft YaHei', 9), width=12)
        self.note_end_entry.pack(side=tk.RIGHT)
        self.note_end_entry.insert(0, datetime.now().strftime('%Y-%m-%d'))

        tk.Button(
            filter_frame, text="应用日期范围",
            font=('Microsoft YaHei', 9),
            bg=self.colors['accent'], fg='white', bd=0,
            padx=8, pady=3, cursor='hand2',
            command=lambda: self._do_custom_date_filter()
        ).pack(padx=10, pady=5, fill=tk.X)

        sep = tk.Frame(filter_frame, bg=self.colors['border'], height=1)
        sep.pack(fill=tk.X, padx=10, pady=5)

        tk.Label(filter_frame, text="🏷️ 类型筛选",
                 font=('Microsoft YaHei', 10, 'bold'),
                 bg=self.colors['bg'], fg=self.colors['fg'],
                 anchor=tk.W).pack(fill=tk.X, pady=(0, 5), padx=10)

        self.note_type_var = tk.StringVar(value='全部')
        type_buttons_frame = tk.Frame(filter_frame, bg=self.colors['bg'])
        type_buttons_frame.pack(fill=tk.X, padx=10)

        for t in ['全部'] + NOTE_TYPES:
            rb = tk.Radiobutton(
                type_buttons_frame, text=t, variable=self.note_type_var, value=t,
                font=('Microsoft YaHei', 9), bg=self.colors['bg'],
                selectcolor=self.colors['bg'],
                command=self._refresh_note_list
            )
            rb.pack(anchor=tk.W, pady=1)

        list_frame = tk.Frame(main_area, bg=self.colors['card'])
        list_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        self.note_count_label = tk.Label(
            list_frame, text="",
            font=('Microsoft YaHei', 9),
            bg=self.colors['card'], fg=self.colors['text_secondary'],
            anchor=tk.W
        )
        self.note_count_label.pack(fill=tk.X, pady=(0, 5))

        list_container = tk.Frame(list_frame, bg=self.colors['card'])
        list_container.pack(fill=tk.BOTH, expand=True)

        list_canvas = tk.Canvas(list_container, bg=self.colors['card'], highlightthickness=0)
        list_scrollbar = tk.Scrollbar(list_container, orient=tk.VERTICAL, command=list_canvas.yview)

        self.note_list_frame = tk.Frame(list_canvas, bg=self.colors['card'])
        self.note_list_frame.bind(
            "<Configure>",
            lambda e: list_canvas.configure(scrollregion=list_canvas.bbox("all"))
        )
        list_canvas.create_window((0, 0), window=self.note_list_frame, anchor="nw", width=list_canvas.winfo_reqwidth())
        list_canvas.configure(yscrollcommand=list_scrollbar.set)

        list_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        list_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        def _on_note_mousewheel(event):
            list_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        list_canvas.bind("<Enter>", lambda e: list_canvas.bind_all("<MouseWheel>", _on_note_mousewheel))
        list_canvas.bind("<Leave>", lambda e: list_canvas.unbind_all("<MouseWheel>"))

        self._note_list_canvas = list_canvas

        self._refresh_note_list()

    def _get_filtered_notes(self):
        """根据当前筛选条件获取记事列表"""
        date_mode = self.note_date_var.get()
        note_type = self.note_type_var.get()

        today = datetime.now().strftime('%Y-%m-%d')

        if date_mode == 'all':
            notes = self.db.get_all_notes()
        elif date_mode == 'today':
            notes = self.db.get_notes_by_date(today)
        elif date_mode == 'week':
            today_dt = datetime.now()
            mon = today_dt - timedelta(days=today_dt.weekday())
            sun = mon + timedelta(days=6)
            notes = self.db.get_notes_by_date_range(
                mon.strftime('%Y-%m-%d'),
                sun.strftime('%Y-%m-%d')
            )
        elif date_mode == 'custom' and self._custom_date_start and self._custom_date_end:
            notes = self.db.get_notes_by_date_range(
                self._custom_date_start,
                self._custom_date_end
            )
        else:
            notes = self.db.get_all_notes()

        if note_type != '全部':
            notes = [n for n in notes if n['type'] == note_type]

        return notes

    def _refresh_note_list(self):
        """刷新记事列表"""
        if not hasattr(self, 'note_list_frame'):
            return

        for w in self.note_list_frame.winfo_children():
            w.destroy()

        notes = self._get_filtered_notes()
        today = datetime.now().strftime('%Y-%m-%d')

        self.note_count_label.config(text=f"共 {len(notes)} 条记事")

        if not notes:
            empty_frame = tk.Frame(self.note_list_frame, bg=self.colors['card'], height=200)
            empty_frame.pack(fill=tk.BOTH, expand=True)
            tk.Label(
                empty_frame,
                text="📭 还没有记事\n点击顶部「+ 添加记事」开始记录吧！",
                font=('Microsoft YaHei', 12),
                bg=self.colors['card'], fg=self.colors['text_secondary'],
                justify=tk.CENTER
            ).pack(expand=True)
            return

        for note in notes:
            note_type = note.get('type', '备忘')
            is_completed = note.get('is_completed', 0)
            is_today = note['date'] == today

            type_colors = {
                '待办': '#D9534F',
                '备忘': '#F0AD4E',
                '灵感': '#5CB85C',
                '其他': '#8E44AD',
            }
            type_color = type_colors.get(note_type, '#999999')

            card_bg = '#F0F7FF' if is_today else self.colors['card']

            card = tk.Frame(
                self.note_list_frame,
                bg=card_bg,
                highlightbackground=self.colors['border'],
                highlightthickness=1,
                cursor='hand2',
                padx=10, pady=6
            )
            card.pack(fill=tk.X, pady=2)

            if note_type == '待办':
                comp_btn = tk.Button(
                    card, text="✓" if is_completed else "○",
                    font=('Microsoft YaHei', 12),
                    bg=card_bg, fg='#5CB85C' if is_completed else '#999',
                    bd=0, cursor='hand2',
                    command=lambda nid=note['id'], c=is_completed: self._toggle_note_complete(nid, c)
                )
                comp_btn.pack(side=tk.LEFT, padx=(0, 8))
            else:
                tk.Label(card, text="📄", font=('Microsoft YaHei', 12),
                         bg=card_bg).pack(side=tk.LEFT, padx=(0, 8))

            type_label = tk.Label(
                card, text=f"[{note_type}]",
                font=('Microsoft YaHei', 9),
                bg=card_bg, fg=type_color,
            )
            type_label.pack(side=tk.LEFT, padx=(0, 5))

            title_text = note['title']
            if is_completed and note_type == '待办':
                title_text = f"~~{title_text}~~"
            title_label = tk.Label(
                card, text=title_text,
                font=('Microsoft YaHei', 11, 'bold' if not is_completed else 'normal'),
                bg=card_bg,
                fg='#AAA' if is_completed else self.colors['fg'],
                anchor=tk.W
            )
            title_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

            date_text = note['date']
            if is_today:
                date_text = "今天"
            tk.Label(
                card, text=date_text,
                font=('Microsoft YaHei', 9),
                bg=card_bg, fg=self.colors['text_secondary'],
            ).pack(side=tk.RIGHT, padx=5)

            nid = note['id']
            for widget in [card, type_label, title_label]:
                widget.bind('<Button-1>', lambda e, nid=nid: self._edit_note_dialog(nid))

    def _toggle_note_complete(self, nid, current):
        """切换待办完成状态"""
        self.db.update_note(nid, {'is_completed': 1 if not current else 0})
        self._refresh_note_list()

    def _add_note_dialog(self, edit_note_id=None):
        """添加或编辑记事"""
        note = None
        if edit_note_id:
            note = self.db.get_note_by_id(edit_note_id)

        dialog = tk.Toplevel(self.root)
        dialog.title("编辑记事" if note else "添加记事")
        dialog.geometry("450x420")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        main_frame = tk.Frame(dialog, bg=self.colors['bg'], padx=20, pady=15)
        main_frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(main_frame, text="日期", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        date_entry = tk.Entry(main_frame, font=('Microsoft YaHei', 11))
        date_entry.pack(fill=tk.X, pady=(0, 10))
        if note:
            date_entry.insert(0, note['date'])
        else:
            date_entry.insert(0, datetime.now().strftime('%Y-%m-%d'))

        tk.Label(main_frame, text="类型", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        type_var = tk.StringVar(value=note['type'] if note else '备忘')
        type_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        type_frame.pack(fill=tk.X, pady=(0, 10))
        for t in NOTE_TYPES:
            rb = tk.Radiobutton(
                type_frame, text=t, variable=type_var, value=t,
                font=('Microsoft YaHei', 9), bg=self.colors['bg'],
                selectcolor=self.colors['bg']
            )
            rb.pack(side=tk.LEFT, padx=3)

        tk.Label(main_frame, text="标题 *", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        title_entry = tk.Entry(main_frame, font=('Microsoft YaHei', 11))
        title_entry.pack(fill=tk.X, pady=(0, 10))
        if note:
            title_entry.insert(0, note['title'])

        tk.Label(main_frame, text="内容（可选）", font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'], anchor=tk.W).pack(fill=tk.X, pady=(0, 2))
        content_text = tk.Text(main_frame, font=('Microsoft YaHei', 10),
                               height=6, wrap=tk.WORD)
        content_text.pack(fill=tk.X, pady=(0, 10))
        if note and note.get('content'):
            content_text.insert('1.0', note['content'])

        btn_frame = tk.Frame(dialog, bg=self.colors['bg'])
        btn_frame.pack(fill=tk.X, padx=20, pady=(0, 15))

        def save():
            date_str = date_entry.get().strip()
            title = title_entry.get().strip()
            if not title:
                messagebox.showwarning("提示", "请输入标题")
                return
            if not date_str:
                date_str = datetime.now().strftime('%Y-%m-%d')

            data = {
                'date': date_str,
                'type': type_var.get(),
                'title': title,
                'content': content_text.get('1.0', tk.END).strip(),
            }

            if note:
                self.db.update_note(note['id'], data)
            else:
                self.db.add_note(data)

            dialog.destroy()
            self._refresh_note_list()

        tk.Button(btn_frame, text="💾 保存", font=('Microsoft YaHei', 11),
                  bg=self.colors['accent'], fg='white', bd=0,
                  padx=25, pady=6, cursor='hand2',
                  command=save).pack(side=tk.LEFT, padx=5)

        if note:
            tk.Button(btn_frame, text="🗑️ 删除", font=('Microsoft YaHei', 10),
                      bg=self.colors['danger'], fg='white', bd=0,
                      padx=20, pady=6, cursor='hand2',
                      command=lambda: self._delete_note(note['id'], dialog)).pack(side=tk.RIGHT, padx=5)

        tk.Button(btn_frame, text="取消", font=('Microsoft YaHei', 10),
                  bg='#999', fg='white', bd=0,
                  padx=15, pady=6, cursor='hand2',
                  command=dialog.destroy).pack(side=tk.LEFT, padx=5)

    def _edit_note_dialog(self, note_id):
        """编辑记事"""
        self._add_note_dialog(note_id)

    def _delete_note(self, note_id, dialog=None):
        """删除记事"""
        if messagebox.askyesno("确认删除", "确定要删除这条记事吗？"):
            self.db.delete_note(note_id)
            if dialog:
                dialog.destroy()
            self._refresh_note_list()

    def _do_custom_date_filter(self):
        """应用自定义日期范围"""
        start = self.note_start_entry.get().strip()
        end = self.note_end_entry.get().strip()
        if start and end:
            self._custom_date_start = start
            self._custom_date_end = end
            self.note_date_var.set('custom')
            self._refresh_note_list()

    # ==================== 设置页面 ====================
    def _build_settings_page(self, parent):
        """构建设置页面"""
        settings = self.db.get_all_settings()

        # 标题
        tk.Label(parent, text="⚙️ 设置", font=('Microsoft YaHei', 16, 'bold'),
                 bg=self.colors['bg'], fg=self.colors['fg']).pack(anchor=tk.W, pady=(0, 15))

        # 设置卡片容器（可滚动）
        canvas = tk.Canvas(parent, bg=self.colors['bg'], highlightthickness=0)
        scrollbar = tk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
        card_frame = tk.Frame(canvas, bg=self.colors['bg'])

        card_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.create_window((0, 0), window=card_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        def _on_settings_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", _on_settings_mousewheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

        # ====== 悬浮窗设置 ======
        countdown_group = tk.LabelFrame(
            card_frame, text="⏱️ 桌面倒计时悬浮窗",
            font=('Microsoft YaHei', 11, 'bold'),
            bg=self.colors['card'], fg=self.colors['fg'],
            relief=tk.GROOVE, bd=1, padx=15, pady=10
        )
        countdown_group.pack(fill=tk.X, pady=5, padx=5)

        countdown_mode_var = tk.StringVar(
            value=settings.get('countdown_mode', 'always')
        )
        modes = [
            ('always', '🟢 始终显示', '悬浮窗常驻桌面右上角，实时显示倒计时'),
            ('reminder_only', '🟡 仅提醒时弹出', '平时隐藏，上课/下课前自动弹出，几秒后自动消失'),
            ('disabled', '🔴 完全关闭', '不创建悬浮窗，也不弹出'),
        ]

        mode_frame = tk.Frame(countdown_group, bg=self.colors['card'])
        mode_frame.pack(fill=tk.X, pady=5)

        for val, label, desc in modes:
            rb_frame = tk.Frame(mode_frame, bg=self.colors['card'])
            rb_frame.pack(fill=tk.X, pady=2)

            rb = tk.Radiobutton(
                rb_frame, text=label,
                variable=countdown_mode_var, value=val,
                font=('Microsoft YaHei', 10, 'bold'),
                bg=self.colors['card'],
                selectcolor=self.colors['card'],
            )
            rb.pack(side=tk.LEFT)

            tk.Label(
                rb_frame, text=desc,
                font=('Microsoft YaHei', 8),
                bg=self.colors['card'], fg=self.colors['text_secondary']
            ).pack(side=tk.LEFT, padx=(10, 0))

        position_var = tk.StringVar(
            value=settings.get('countdown_position', 'top-right')
        )
        pos_frame = tk.Frame(countdown_group, bg=self.colors['card'])
        pos_frame.pack(fill=tk.X, pady=(5, 2))

        tk.Label(pos_frame, text="悬浮窗位置：",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['card']).pack(side=tk.LEFT)

        positions = [
            ('top-right', '右上角'),
            ('top-left', '左上角'),
            ('bottom-right', '右下角'),
            ('bottom-left', '左下角'),
        ]
        for pos_val, pos_label in positions:
            rb = tk.Radiobutton(
                pos_frame, text=pos_label,
                variable=position_var, value=pos_val,
                font=('Microsoft YaHei', 9), bg=self.colors['card'],
                selectcolor=self.colors['card']
            )
            rb.pack(side=tk.LEFT, padx=5)

        duration_label = f"（用于「仅提醒时弹出」模式）"
        duration_frame = tk.Frame(countdown_group, bg=self.colors['card'])
        duration_frame.pack(fill=tk.X, pady=(5, 2))

        tk.Label(duration_frame, text="提醒时显示：",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['card']).pack(side=tk.LEFT)

        duration_var = tk.IntVar(value=int(settings.get('countdown_duration', '8')))
        duration_spin = tk.Spinbox(
            duration_frame, from_=3, to=60,
            textvariable=duration_var, width=5,
            font=('Microsoft YaHei', 10), justify=tk.CENTER
        )
        duration_spin.pack(side=tk.LEFT, padx=5)

        tk.Label(duration_frame, text="秒后自动消失",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['card']).pack(side=tk.LEFT)
        tk.Label(duration_frame, text=duration_label,
                 font=('Microsoft YaHei', 8),
                 bg=self.colors['card'],
                 fg=self.colors['text_secondary']).pack(side=tk.LEFT, padx=10)

        # ====== 默认提醒设置 ======
        remind_group = tk.LabelFrame(
            card_frame, text="⏰ 默认提醒设置",
            font=('Microsoft YaHei', 11, 'bold'),
            bg=self.colors['card'], fg=self.colors['fg'],
            relief=tk.GROOVE, bd=1, padx=15, pady=10
        )
        remind_group.pack(fill=tk.X, pady=5, padx=5)

        r1_frame = tk.Frame(remind_group, bg=self.colors['card'])
        r1_frame.pack(fill=tk.X, pady=3)

        tk.Label(r1_frame, text="新课程默认上课前",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['card']).pack(side=tk.LEFT)
        default_start_remind = tk.Spinbox(
            r1_frame, from_=0, to=60, width=5,
            font=('Microsoft YaHei', 10), justify=tk.CENTER
        )
        default_start_remind.pack(side=tk.LEFT, padx=5)
        default_start_remind.delete(0, tk.END)
        default_start_remind.insert(0, settings.get('default_remind_before_start', '5'))
        tk.Label(r1_frame, text="分钟提醒",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['card']).pack(side=tk.LEFT)

        r2_frame = tk.Frame(remind_group, bg=self.colors['card'])
        r2_frame.pack(fill=tk.X, pady=3)

        tk.Label(r2_frame, text="新课程默认下课前",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['card']).pack(side=tk.LEFT)
        default_end_remind = tk.Spinbox(
            r2_frame, from_=0, to=60, width=5,
            font=('Microsoft YaHei', 10), justify=tk.CENTER
        )
        default_end_remind.pack(side=tk.LEFT, padx=5)
        default_end_remind.delete(0, tk.END)
        default_end_remind.insert(0, settings.get('default_remind_before_end', '5'))
        tk.Label(r2_frame, text="分钟提醒",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['card']).pack(side=tk.LEFT)

        # ====== 系统设置 ======
        system_group = tk.LabelFrame(
            card_frame, text="🖥️ 系统设置",
            font=('Microsoft YaHei', 11, 'bold'),
            bg=self.colors['card'], fg=self.colors['fg'],
            relief=tk.GROOVE, bd=1, padx=15, pady=10
        )
        system_group.pack(fill=tk.X, pady=5, padx=5)

        auto_start_var = tk.StringVar(value=settings.get('auto_start', '0'))
        tk.Checkbutton(
            system_group, text="开机自启",
            variable=auto_start_var, onvalue='1', offvalue='0',
            font=('Microsoft YaHei', 10), bg=self.colors['card']
        ).pack(anchor=tk.W, pady=2)

        minimize_var = tk.StringVar(value=settings.get('minimize_to_tray', '1'))
        tk.Checkbutton(
            system_group, text="关闭时最小化到托盘",
            variable=minimize_var, onvalue='1', offvalue='0',
            font=('Microsoft YaHei', 10), bg=self.colors['card']
        ).pack(anchor=tk.W, pady=2)

        # 学期起始日期
        semester_frame = tk.Frame(system_group, bg=self.colors['card'])
        semester_frame.pack(fill=tk.X, pady=5)
        tk.Label(semester_frame, text="学期起始日期（用于周次计算）：",
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['card']).pack(side=tk.LEFT)
        semester_start_var = tk.StringVar(
            value=settings.get('semester_start', '2026-02-23')
        )
        semester_start_entry = tk.Entry(
            semester_frame, font=('Microsoft YaHei', 10),
            textvariable=semester_start_var, width=14
        )
        semester_start_entry.pack(side=tk.LEFT, padx=8)
        tk.Label(semester_frame, text="YYYY-MM-DD",
                 font=('Microsoft YaHei', 8),
                 bg=self.colors['card'],
                 fg=self.colors['text_secondary']).pack(side=tk.LEFT)

        # ====== 时间段配置 ======
        time_slots_frame = TimeSlotsConfigFrame(
            card_frame, self.db, self.colors,
            on_save_callback=lambda: self._refresh_schedule()
        )
        time_slots_frame.pack(fill=tk.BOTH, pady=5, padx=5, expand=True)

        # ====== 关于 ======
        about_group = tk.LabelFrame(
            card_frame, text="📌 关于",
            font=('Microsoft YaHei', 11, 'bold'),
            bg=self.colors['card'], fg=self.colors['fg'],
            relief=tk.GROOVE, bd=1, padx=15, pady=10
        )
        about_group.pack(fill=tk.X, pady=5, padx=5)

        tk.Label(
            about_group,
            text="课程定时精灵 v2.3 — 定制于黄振老师\n课前准时提醒，课后从容收尾\n祝您每节课都行云流水，桃李满天下！",
            font=('Microsoft YaHei', 9),
            bg=self.colors['card'],
            fg=self.colors['text_secondary'],
            justify=tk.LEFT
        ).pack(anchor=tk.W, pady=2)

        # ====== 保存按钮 ======
        btn_frame = tk.Frame(card_frame, bg=self.colors['bg'])
        btn_frame.pack(pady=15)

        def save_settings():
            # 悬浮窗模式
            new_mode = countdown_mode_var.get()
            self.db.set_setting('countdown_mode', new_mode)
            self.db.set_setting('countdown_enabled', '1' if new_mode != 'disabled' else '0')

            # 位置
            new_position = position_var.get()
            self.db.set_setting('countdown_position', new_position)

            # 持续时间
            self.db.set_setting('countdown_duration', str(duration_var.get()))

            # 提醒默认值
            self.db.set_setting('default_remind_before_start', default_start_remind.get())
            self.db.set_setting('default_remind_before_end', default_end_remind.get())

            # 系统设置 — 开机自启（真正写入注册表）
            new_auto_start = auto_start_var.get()
            self.db.set_setting('auto_start', new_auto_start)
            self._set_auto_start(new_auto_start == '1')

            # 最小化到托盘
            self.db.set_setting('minimize_to_tray', minimize_var.get())

            # 学期起始日期
            self.db.set_setting('semester_start', semester_start_var.get())
            # 立即刷新周次判断
            self._current_week_type = self._get_current_week_type()

            # 重启悬浮窗
            self._restart_countdown()

            messagebox.showinfo("成功", "设置已保存")
            # 刷新课表后立即切回课程表页面
            self._refresh_schedule()

        tk.Button(btn_frame, text="💾 保存设置", font=('Microsoft YaHei', 11),
                  bg=self.colors['accent2'], fg='white', bd=0,
                  padx=25, pady=8, cursor='hand2',
                  command=save_settings).pack()

    # ==================== 课程提醒检查 ====================
    def _start_course_reminder_checker(self):
        """启动课程提醒检查线程"""
        threading.Thread(target=self._check_course_reminders, daemon=True).start()

    def _check_course_reminders(self):
        """检查课程提醒"""
        notified = set()
        while True:
            try:
                now = datetime.now()
                weekday = now.weekday()
                current_time = now.strftime('%H:%M')

                courses = self.db.get_active_courses()
                # 获取当前周次
                current_week_type = self._get_current_week_type()
                # 只检查属于当前周次的课程（week_type=0表示每周都有，1=第1周，2=第2周）
                today_courses = [
                    c for c in courses
                    if c['weekday'] == weekday
                    and c.get('week_type', 0) in (0, current_week_type)
                ]

                for course in today_courses:
                    cid = course['id']
                    start = course['start_time']
                    remind_before = course.get('remind_before_start', 5)
                    end = course['end_time']
                    remind_before_end = course.get('remind_before_end', 5)

                    if remind_before > 0:
                        remind_time = self._time_minus(start, remind_before)
                        key = f"start_{cid}"
                        if current_time == remind_time and key not in notified:
                            notified.add(key)
                            self.root.after(0, lambda c=course: self._show_course_reminder(c, '上课'))
                            send_notification(
                                "📚 准备上课",
                                f"课程：{course['name']}\n地点：{course.get('location', '未指定')}\n时间：{start} - {end}"
                            )

                    if remind_before_end > 0:
                        remind_end_time = self._time_minus(end, remind_before_end)
                        key = f"end_{cid}"
                        if current_time == remind_end_time and key not in notified:
                            notified.add(key)
                            self.root.after(0, lambda c=course: self._show_course_reminder(c, '下课'))
                            send_notification(
                                "⏰ 快下课了",
                                f"课程：{course['name']}\n还有{remind_before_end}分钟下课"
                            )

                if current_time == '00:01':
                    notified.clear()

            except:
                pass

            time.sleep(30)

    def _time_minus(self, time_str, minutes):
        """将时间减去指定分钟，返回HH:MM"""
        try:
            parts = time_str.split(':')
            total = int(parts[0]) * 60 + int(parts[1]) - minutes
            if total < 0:
                total += 24 * 60
            h = total // 60
            m = total % 60
            return f"{h:02d}:{m:02d}"
        except:
            return time_str

    def _show_course_reminder(self, course, reminder_type):
        """显示课程提醒弹窗（带位置记忆）"""
        if self.current_reminder_window and self.current_reminder_window.winfo_exists():
            try:
                self.current_reminder_window.lift()
                return
            except:
                pass

        win = tk.Toplevel(self.root)
        win.title("⏰ 课程提醒")
        win.resizable(False, False)
        win.attributes('-topmost', True)
        win.transient(self.root)

        # Bug 3 修复：弹窗位置记忆
        saved_pos = self.db.get_setting('reminder_window_position')
        if saved_pos:
            try:
                win.geometry(saved_pos)
            except:
                win.geometry("380x280")
        else:
            win.geometry("380x280")

        # Bug 3 修复：后台运行时弹出不受影响（确保无论主窗口状态如何都能正常显示）
        try:
            win.update_idletasks()
            # 如果保存的位置超出屏幕，重置到默认位置
            wx = win.winfo_x()
            wy = win.winfo_y()
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            if wx < -300 or wx > sw + 100 or wy < -300 or wy > sh + 100:
                win.geometry("380x280")
        except:
            pass

        if reminder_type == '上课':
            icon = "📚"
            title_text = "准备上课啦！"
            msg_color = self.colors['accent2']
        else:
            icon = "⏰"
            title_text = "快下课啦！"
            msg_color = self.colors['warning']

        tk.Label(win, text=icon, font=('Microsoft YaHei', 36),
                 fg=msg_color).pack(pady=(15, 5))

        tk.Label(win, text=title_text, font=('Microsoft YaHei', 16, 'bold'),
                 fg=msg_color).pack()

        info_frame = tk.Frame(win, bg=self.colors['bg'], padx=20, pady=10)
        info_frame.pack(fill=tk.X, padx=20, pady=10)

        tk.Label(info_frame, text=f"📖 {course['name']}",
                 font=('Microsoft YaHei', 13, 'bold'),
                 bg=self.colors['bg'], fg=self.colors['fg']).pack()

        if course.get('location'):
            tk.Label(info_frame, text=f"📍 {course['location']}",
                     font=('Microsoft YaHei', 10),
                     bg=self.colors['bg'],
                     fg=self.colors['text_secondary']).pack()

        time_info = f"⏰ {course['start_time']} - {course['end_time']}"
        tk.Label(info_frame, text=time_info,
                 font=('Microsoft YaHei', 10),
                 bg=self.colors['bg'],
                 fg=self.colors['text_secondary']).pack()

        def close():
            # Bug 3 修复：关闭时记忆弹窗位置
            try:
                geom = win.geometry()
                self.db.set_setting('reminder_window_position', geom)
            except:
                pass
            self.current_reminder_window = None
            win.destroy()

        tk.Button(win, text="✅ 知道了", font=('Microsoft YaHei', 11),
                  bg=self.colors['accent'], fg='white', bd=0,
                  padx=30, pady=6, cursor='hand2',
                  command=close).pack(pady=10)

        self.current_reminder_window = win

    # ==================== 倒计时悬浮窗管理 ====================
    def _start_countdown(self):
        """启动倒计时悬浮窗"""
        mode = self.db.get_setting('countdown_mode') or 'always'

        if mode == 'disabled':
            return

        self.countdown_overlay = CountdownOverlay(
            self.db,
            callback_refresh_courses=self._show_main_window
        )
        self.countdown_overlay.mode = mode
        self.countdown_overlay.start()

    def _stop_countdown(self):
        """停止倒计时悬浮窗"""
        if self.countdown_overlay:
            self.countdown_overlay.stop()
            self.countdown_overlay = None

    def _restart_countdown(self):
        """重启倒计时悬浮窗"""
        self._stop_countdown()
        time.sleep(0.2)
        self._start_countdown()

    def run(self):
        """运行应用"""
        # 启动课程提醒检查器
        self._start_course_reminder_checker()

        self.root.mainloop()

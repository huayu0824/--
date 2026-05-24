"""
设置页面 - 时间段配置面板
"""
import tkinter as tk
from tkinter import messagebox
from datetime import datetime


class TimeSlotsConfigFrame(tk.LabelFrame):
    """时间段配置面板（冬/夏双套 + 切换）"""

    def __init__(self, parent, db, colors, on_save_callback=None):
        super().__init__(
            parent,
            text="⏱️ 时间段配置（课程表左侧时间轴）",
            font=('Microsoft YaHei', 11, 'bold'),
            bg=colors['card'], fg=colors['fg'],
            relief=tk.GROOVE, bd=1, padx=15, pady=10
        )
        self.db = db
        self.colors = colors
        self.on_save_callback = on_save_callback

        self.config = db.get_time_slots_config()
        self.season_var = tk.StringVar(value=self.config.get('active_season', 'winter'))
        self.slot_entries = {}  # {(season, idx): [name_var, start_var, end_var]}

        self._build_ui()

    def _build_ui(self):
        # ---- 季节切换 ----
        toggle_frame = tk.Frame(self, bg=self.colors['card'])
        toggle_frame.pack(fill=tk.X, pady=(0, 8))

        tk.Label(
            toggle_frame,
            text="当前使用：",
            font=('Microsoft YaHei', 10),
            bg=self.colors['card']
        ).pack(side=tk.LEFT)

        for season_key, season_label in [('winter', '❄️ 冬令时'), ('summer', '☀️ 夏令时')]:
            rb = tk.Radiobutton(
                toggle_frame, text=season_label,
                variable=self.season_var, value=season_key,
                font=('Microsoft YaHei', 10, 'bold'),
                bg=self.colors['card'],
                selectcolor=self.colors['card'],
                command=self._on_season_toggle
            )
            rb.pack(side=tk.LEFT, padx=10)

        # ---- 时间段列表（带滚动条） ----
        list_container = tk.Frame(self, bg=self.colors['card'])
        list_container.pack(fill=tk.BOTH, expand=True, pady=5)

        # 表头
        header = tk.Frame(list_container, bg=self.colors['bg'])
        header.pack(fill=tk.X, pady=(0, 3))
        for i, text in enumerate(["序号", "名称", "开始", "结束", "操作"]):
            widths = [4, 12, 6, 6, 6]
            tk.Label(
                header, text=text, width=widths[i],
                font=('Microsoft YaHei', 9, 'bold'),
                bg=self.colors['bg'], fg=self.colors['text_secondary']
            ).pack(side=tk.LEFT, padx=1)

        # 滚动区域
        canvas = tk.Canvas(list_container, bg=self.colors['card'], highlightthickness=0, height=320)
        scrollbar = tk.Scrollbar(list_container, orient=tk.VERTICAL, command=canvas.yview)
        self.scrollable_frame = tk.Frame(canvas, bg=self.colors['card'])

        self.scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self._list_canvas = canvas

        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", _on_mousewheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

        # 填充时间段行
        self._render_slots()

        # ---- 底部操作按钮 ----
        btn_frame = tk.Frame(self, bg=self.colors['card'])
        btn_frame.pack(fill=tk.X, pady=(8, 0))

        tk.Button(
            btn_frame, text="➕ 添加时间段",
            font=('Microsoft YaHei', 9),
            bg=self.colors['accent'], fg='white', bd=0,
            padx=12, pady=3, cursor='hand2',
            command=self._add_slot
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="💾 保存时间段配置",
            font=('Microsoft YaHei', 9),
            bg=self.colors['accent2'], fg='white', bd=0,
            padx=12, pady=3, cursor='hand2',
            command=self._save_config
        ).pack(side=tk.LEFT, padx=2)

        tk.Button(
            btn_frame, text="↩️ 恢复默认",
            font=('Microsoft YaHei', 9),
            bg='#999', fg='white', bd=0,
            padx=10, pady=3, cursor='hand2',
            command=self._reset_to_default
        ).pack(side=tk.LEFT, padx=2)

    def _render_slots(self):
        """重新渲染时间段列表"""
        for w in self.scrollable_frame.winfo_children():
            w.destroy()
        self.slot_entries.clear()

        season = self.season_var.get()
        slots = self.config.get(season, [])

        for idx, slot in enumerate(slots):
            row = tk.Frame(self.scrollable_frame, bg=self.colors['card'])
            row.pack(fill=tk.X, pady=1)

            # 序号
            tk.Label(
                row, text=str(idx + 1), width=4,
                font=('Microsoft YaHei', 9),
                bg=self.colors['card'], fg=self.colors['text_secondary']
            ).pack(side=tk.LEFT)

            # 名称
            name_var = tk.StringVar(value=slot.get('name', ''))
            name_entry = tk.Entry(row, textvariable=name_var, width=12, font=('Microsoft YaHei', 9))
            name_entry.pack(side=tk.LEFT, padx=1)

            # 开始
            start_var = tk.StringVar(value=slot.get('start', ''))
            start_entry = tk.Entry(row, textvariable=start_var, width=6, font=('Microsoft YaHei', 9), justify=tk.CENTER)
            start_entry.pack(side=tk.LEFT, padx=1)

            # 结束
            end_var = tk.StringVar(value=slot.get('end', ''))
            end_entry = tk.Entry(row, textvariable=end_var, width=6, font=('Microsoft YaHei', 9), justify=tk.CENTER)
            end_entry.pack(side=tk.LEFT, padx=1)

            # 操作按钮
            def make_delete(idx=idx):
                self._delete_slot(idx)

            tk.Button(
                row, text="🗑️", width=3,
                font=('Microsoft YaHei', 8),
                bg='#F5F5F5', fg='#D9534F', bd=1,
                cursor='hand2', command=make_delete
            ).pack(side=tk.LEFT, padx=2)

            self.slot_entries[(season, idx)] = (name_var, start_var, end_var)

    def _reindex_slots(self):
        """删除后重新整理索引"""
        season = self.season_var.get()
        slots = self.config.get(season, [])
        # 刷新UI
        self._render_slots()

    def _add_slot(self):
        """添加空白时间段"""
        season = self.season_var.get()
        new_slot = {"name": "", "start": "08:00", "end": "08:45"}
        self.config.setdefault(season, []).append(new_slot)
        self._render_slots()

    def _delete_slot(self, idx):
        """删除时间段"""
        season = self.season_var.get()
        slots = self.config.get(season, [])
        if 0 <= idx < len(slots):
            if messagebox.askyesno("确认删除", f"确定要删除「{slots[idx].get('name', '未命名')}」吗？"):
                slots.pop(idx)
                self._render_slots()

    def _on_season_toggle(self):
        """切换冬/夏令时（仅切换显示，不保存）"""
        self._render_slots()

    def _save_config(self):
        """保存所有配置"""
        season = self.season_var.get()

        # 从 UI 收集数据
        slots = []
        idx = 0
        while (season, idx) in self.slot_entries:
            name_var, start_var, end_var = self.slot_entries[(season, idx)]
            name = name_var.get().strip()
            start = start_var.get().strip()
            end = end_var.get().strip()
            if name:
                slots.append({"name": name, "start": start, "end": end})
            idx += 1

        self.config[season] = slots
        self.config['active_season'] = self.season_var.get()
        self.db.save_time_slots_config(self.config)

        if self.on_save_callback:
            self.on_save_callback()

        messagebox.showinfo("保存成功", "时间段配置已保存\n课程表将自动使用新配置")

    def _reset_to_default(self):
        """恢复默认配置"""
        if messagebox.askyesno("确认重置", "确定要恢复默认的时间段配置吗？\n所有自定义时间段将被覆盖。"):
            # 重新获取默认配置（Database.get_time_slots_config 自带了默认值）
            self.db.set_setting('time_slots_config', '')
            self.config = self.db.get_time_slots_config()
            self.season_var.set(self.config.get('active_season', 'winter'))
            self._render_slots()
            messagebox.showinfo("已重置", "已恢复默认时间段配置")

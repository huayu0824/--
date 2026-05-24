"""
通知工具 - 系统托盘和提醒弹窗
"""
import os
import sys
import threading
import time
from datetime import datetime
from plyer import notification


def send_notification(title: str, message: str, timeout: int = 5):
    """发送系统通知"""
    try:
        notification.notify(
            title=title,
            message=message,
            timeout=timeout,
            app_icon=None,
        )
    except Exception:
        pass  # 如果系统通知失败，静默处理


class ReminderChecker(threading.Thread):
    """后台线程 - 每分钟检查是否有到期的提醒"""

    def __init__(self, database, callback):
        super().__init__()
        self.database = database
        self.callback = callback  # 回调函数，触发提醒弹窗
        self.running = True
        self.daemon = True

    def run(self):
        while self.running:
            try:
                now = datetime.now()
                current_date = now.strftime('%Y-%m-%d')
                current_time = now.strftime('%H:%M')

                reminders = self.database.get_active_reminders()
                for r in reminders:
                    rid, title, content, rdate, rtime, rtype, rmethod, task, music, app_path, web_url, repeat, is_active, *_ = r

                    # 检查日期是否匹配
                    date_match = False
                    if repeat == '每天':
                        date_match = True
                    elif repeat == '一次性' and rdate == current_date:
                        date_match = True
                    elif repeat == '每周' and rdate:
                        try:
                            wd = datetime.strptime(rdate, '%Y-%m-%d').weekday()
                            date_match = (wd == now.weekday())
                        except:
                            date_match = (rdate == current_date)
                    elif rdate == current_date:
                        date_match = True

                    # 检查时间是否匹配（精确到分钟）
                    time_match = (rtime == current_time)

                    if date_match and time_match and is_active:
                        # 触发提醒
                        self.callback({
                            'id': rid,
                            'title': title,
                            'content': content,
                            'type': rtype,
                            'method': rmethod,
                            'task': task,
                            'music': music,
                            'app_path': app_path,
                            'web_url': web_url,
                            'repeat': repeat,
                        })

                        # 如果是一次性提醒，自动停用
                        if repeat == '一次性':
                            self.database.update_reminder(rid, {'is_active': 0})

            except Exception:
                pass

            # 每分钟检查一次
            time.sleep(30)

    def stop(self):
        self.running = False

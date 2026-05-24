"""
课程定时精灵 - 主程序入口
为你的大学生活定制每日课程提醒
"""
import sys
import os

# 确保当前目录在路径中
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ui.main_window import CourseReminderApp


def main():
    app = CourseReminderApp()
    app.run()


if __name__ == "__main__":
    main()

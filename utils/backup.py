"""备份工具 - 数据导入导出"""
import os, json
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class BackupManager:
    def __init__(self, database):
        self.db = database

    def _write_file(self, filepath: str, content: str):
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)

    def _read_file(self, filepath: str) -> str:
        with open(filepath, 'r', encoding='utf-8') as f:
            return f.read()

    def export_to_file(self, filepath: str, encrypt_password: str = None) -> bool:
        """导出数据到文件，支持可选加密"""
        data = self.db.export_all_data()

        if encrypt_password:
            from utils.crypto import encrypt_data
            json_str = json.dumps(data, ensure_ascii=False, indent=2)
            self._write_file(filepath, encrypt_data(json_str, encrypt_password))
        else:
            self._write_file(filepath, json.dumps(data, ensure_ascii=False, indent=2))
        return True

    def import_from_file(self, filepath: str, decrypt_password: str = None):
        """从文件导入数据"""
        raw = self._read_file(filepath)

        if decrypt_password:
            from utils.crypto import decrypt_data
            json_str = decrypt_data(raw, decrypt_password)
            if not json_str:
                raise ValueError("解密失败，密码错误")
            data = json.loads(json_str)
        else:
            data = json.loads(raw)
        return self.db.import_all_data(data)

    def auto_backup(self, backup_dir: str = None) -> str:
        """自动备份到指定目录，返回文件路径"""
        if backup_dir is None:
            backup_dir = os.path.join(BASE_DIR, "backup")
        os.makedirs(backup_dir, exist_ok=True)

        filename = f"backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        filepath = os.path.join(backup_dir, filename)
        self.export_to_file(filepath)
        return filepath

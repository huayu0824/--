"""AES-256 加密/解密工具"""
import hashlib, base64, os, string, secrets
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


def _derive_key(password: str, salt: bytes = None) -> tuple:
    """从密码派生密钥，返回 (key, salt)"""
    if salt is None:
        salt = os.urandom(16)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=600000)
    return base64.urlsafe_b64encode(kdf.derive(password.encode())), salt


def hash_password(password: str) -> str:
    """SHA-256 哈希密码（用于存储验证）"""
    return hashlib.sha256(password.encode()).hexdigest()


def verify_password(password: str, stored_hash: str) -> bool:
    return hash_password(password) == stored_hash


def encrypt_data(data: str, password: str, stored_salt: bytes = None) -> str:
    """加密数据，返回 base64(salt + 密文)"""
    key, salt = _derive_key(password, stored_salt)
    return base64.b64encode(salt + Fernet(key).encrypt(data.encode())).decode()


def decrypt_data(encrypted_data: str, password: str) -> str:
    """解密数据，失败返回空字符串"""
    try:
        raw = base64.b64decode(encrypted_data.encode())
        key, _ = _derive_key(password, raw[:16])
        return Fernet(key).decrypt(raw[16:]).decode()
    except Exception:
        return ""


def generate_password(length: int = 16) -> str:
    """生成随机强密码"""
    chars = string.ascii_letters + string.digits + "!@#$%^&*"
    return ''.join(secrets.choice(chars) for _ in range(length))

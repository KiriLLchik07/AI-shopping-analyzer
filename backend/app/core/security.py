from pwdlib import PasswordHash

password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """Вычисляет хеш пароля для хранения."""
    return password_hash.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    """Проверяет соответствие пароля сохранённому хешу."""
    return password_hash.verify(password, hashed_password)

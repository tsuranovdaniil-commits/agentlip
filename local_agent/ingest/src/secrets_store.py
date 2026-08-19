"""
Хранение учетных данных подключений.

Пароли к сетевым шарам шифруются ключом, который лежит отдельным файлом с
правами 0600. Это защищает от утечки при копировании базы или попадании ее в
резервную копию, но не является полноценным хранилищем секретов: тот, кто
получил доступ к каталогу /data, получит и ключ. Для боевого контура
предусмотрен переход на внешнее хранилище — см. INGEST_SECRET_KEY.
"""
import base64
import os

from cryptography.fernet import Fernet, InvalidToken

_KEY_FILENAME = "secret.key"


def _key_path(data_dir: str) -> str:
    return os.path.join(data_dir, _KEY_FILENAME)


def load_key(data_dir: str) -> bytes:
    """Ключ из переменной окружения, иначе из файла, иначе создается новый."""
    env_key = os.environ.get("INGEST_SECRET_KEY", "").strip()
    if env_key:
        # Допускаем и «сырой» ключ Fernet, и произвольную строку.
        try:
            Fernet(env_key.encode())
            return env_key.encode()
        except Exception:
            digest = base64.urlsafe_b64encode(env_key.encode().ljust(32, b"0")[:32])
            return digest

    path = _key_path(data_dir)
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read().strip()

    os.makedirs(data_dir, exist_ok=True)
    key = Fernet.generate_key()
    with open(path, "wb") as f:
        f.write(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


class SecretBox:
    def __init__(self, data_dir: str):
        self._fernet = Fernet(load_key(data_dir))

    def encrypt(self, plaintext: str) -> str:
        if plaintext is None:
            return ""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        if not token:
            return ""
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken:
            raise RuntimeError(
                "Не удалось расшифровать учетные данные: ключ не совпадает. "
                "Подключение нужно завести заново."
            )

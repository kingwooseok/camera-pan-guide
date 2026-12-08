"""같은 PC에 연결한 기기를 접속 코드로 등록한다."""
import hashlib
import hmac
import os
import secrets
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Request


class Access:
    def __init__(self, root):
        path = Path(root) / '.access-key'
        if not path.exists():
            fd, name = tempfile.mkstemp(dir=root, prefix='.key-')
            try:
                with os.fdopen(fd, 'w') as out:
                    out.write(secrets.token_hex(32))
                try: os.link(name, path)
                except FileExistsError: pass
            finally:
                Path(name).unlink(missing_ok=True)
        self.secret = path.read_text().strip()
        if len(self.secret) != 64:
            raise RuntimeError('접속 키 파일을 읽을 수 없습니다.')
        self.code = self.secret[:8].upper()

    def session(self):
        expires = str(int(time.time()) + 7 * 86400)
        signature = hmac.new(self.secret.encode(), expires.encode(), hashlib.sha256).hexdigest()
        return expires + '.' + signature

    def allowed(self, request: Request):
        token = request.headers.get('X-Pan-Access', '')
        if token and hmac.compare_digest(token.encode(), self.secret.encode()):
            return True
        try:
            expires, signature = request.cookies.get('pan_session', '').split('.')
            if int(expires) <= time.time(): return False
            expected = hmac.new(self.secret.encode(), expires.encode(), hashlib.sha256).hexdigest()
            return hmac.compare_digest(signature.encode(), expected.encode())
        except (ValueError, TypeError):
            return False


def same_origin(request: Request):
    if request.headers.get('X-Pan-Request') != '1': return False
    if request.headers.get('Sec-Fetch-Site') == 'cross-site': return False
    origin = request.headers.get('Origin')
    if not origin: return True
    try: parsed = urlsplit(origin)
    except ValueError: return False
    scheme = request.headers.get('X-Forwarded-Proto', request.url.scheme)
    return parsed.scheme == scheme and parsed.netloc == request.headers.get('host')

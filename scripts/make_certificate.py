"""휴대폰이 신뢰할 로컬 인증서와 PC 접속용 인증서를 만든다."""
import argparse
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID


def save_key(key, path):
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def write_setup(ip, public, root):
    """Android 설정에서 설치할 인증서와 접속 순서를 함께 제공한다."""
    (public / 'pan-guide-ca.cer').write_bytes(root.public_bytes(serialization.Encoding.DER))
    (public / 'pan-guide-ca.crt').write_bytes(root.public_bytes(serialization.Encoding.PEM))
    (public / 'index.html').write_text(f'''<!doctype html>
<html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pan Guide 접속</title><style>
body{{font-family:system-ui,sans-serif;max-width:580px;margin:24px auto;padding:24px;line-height:1.75;color:#222}}
h1{{font-size:27px;margin:8px 0}}h2{{font-size:19px;margin:30px 0 8px}}p{{margin:8px 0}}
a{{color:#222}}.button{{display:inline-block;padding:11px 18px;background:#222;color:white;border-radius:8px;text-decoration:none;margin:8px 0}}
.path{{padding:14px;background:#f2f2f2;border-radius:8px}}small{{color:#555}}code{{overflow-wrap:anywhere}}
</style><main><small>안드로이드 · Chrome</small><h1>휴대폰 촬영 준비</h1>
<h2>1. 인증서 저장</h2><a class="button" href="pan-guide-ca.crt" download>인증서 다운로드</a>
<p><code>pan-guide-ca.crt</code>를 휴대폰에 저장합니다.</p>
<h2>2. 설정에서 CA 인증서 설치</h2>
<p class="path">설정 → 보안 및 개인정보 보호 → 기타 보안 설정 → 기기 저장공간에서 설치 → <b>CA 인증서</b></p>
<p>메뉴를 찾기 어려우면 설정 검색창에 <b>인증서 설치</b>를 입력합니다. 잠금 해제 후 Download 폴더의 <code>pan-guide-ca.crt</code>를 선택합니다.</p>
<p>다운로드 목록이나 ‘내 파일’에서 파일을 바로 열었을 때 설치가 막히면 위 설정 메뉴에서 선택합니다.</p>
<details><summary>파일이 선택되지 않을 때</summary><p><a href="pan-guide-ca.cer" download>CER 형식 다운로드</a> 후 같은 CA 인증서 메뉴에서 선택합니다. 파일 이름이 회색이면 ‘내부 저장공간 → Download’에서 찾아 선택합니다.</p></details>
<h2>3. 촬영 화면 열기</h2><a class="button" href="https://{ip}:8443/">Pan Guide 열기</a>
<p>PC에 표시된 접속 코드를 입력하고 카메라 준비 → 회전 센서 보정 → 촬영 시작 순서로 진행합니다.</p>
<p><small>접속 주소: https://{ip}:8443/</small></p></main></html>''', encoding='utf-8')


def create(ip, out):
    out.mkdir(parents=True, exist_ok=True)
    public = out / 'public'; public.mkdir(exist_ok=True)
    now = datetime.now(timezone.utc)
    if (out / 'root.key').exists() and (out / 'root.crt').exists():
        root_key = serialization.load_pem_private_key((out / 'root.key').read_bytes(), password=None)
        root = x509.load_pem_x509_certificate((out / 'root.crt').read_bytes())
    else:
        root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Pan Guide Local CA')])
        root = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(root_key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5))
                .not_valid_after(now+timedelta(days=90))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
                .sign(root_key, hashes.SHA256()))
        save_key(root_key, out / 'root.key')
        (out / 'root.crt').write_bytes(root.public_bytes(serialization.Encoding.PEM))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Pan Guide')])
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(root.subject).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5))
                   .not_valid_after(now+timedelta(days=30))
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),x509.IPAddress(ip_address('127.0.0.1')),x509.IPAddress(ip_address(ip))]), critical=False)
                   .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                   .sign(root_key, hashes.SHA256()))
    save_key(key, out / 'server.key')
    (out / 'server.crt').write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    write_setup(ip, public, root)
    print(f'Phone setup: http://{ip}:8080/setup/')
    print(f'Capture: https://{ip}:8443/')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--ip', required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    create(args.ip, args.out)

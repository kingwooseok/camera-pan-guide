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
    (public / 'pan-guide-ca.cer').write_bytes(root.public_bytes(serialization.Encoding.DER))
    (public / 'index.html').write_text(f'''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Pan Guide 접속</title><style>body{{font-family:sans-serif;max-width:560px;margin:50px auto;padding:24px;line-height:1.8;color:#222}}a{{color:#222}}li{{margin:18px 0}}</style><h1>휴대폰 촬영 준비</h1><ol><li><a href="pan-guide-ca.cer" download>접속용 인증서 다운로드</a></li><li>휴대폰 설정에서 <b>CA 인증서 설치</b>를 검색하고 다운로드한 pan-guide-ca.cer 파일을 선택합니다.</li><li><a href="https://{ip}:8443/">Pan Guide 열기</a></li></ol><p>카메라 준비 → 회전 센서 보정 → 촬영 시작</p><p>주소: https://{ip}:8443/</p></html>''', encoding='utf-8')
    print(f'Phone setup: http://{ip}:8080/setup/')
    print(f'Capture: https://{ip}:8443/')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--ip', required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    create(args.ip, args.out)

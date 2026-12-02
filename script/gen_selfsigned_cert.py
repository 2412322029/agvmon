#!/usr/bin/env python3
"""生成本地 CA + 服务端证书，用于局域网 HTTPS。

手机浏览器只有在 HTTPS（或 localhost）下才允许调用摄像头，PWA 安装也需要
HTTPS。这里生成一个本地 CA 和一张带局域网 IP 的服务器证书：

    python script/gen_selfsigned_cert.py
    python script/gen_selfsigned_cert.py --ip 192.168.1.20 --ip 10.0.0.5

然后把输出提示里的两行配置加到 config.toml 的 [web] 段并重启服务：

    ssl_certfile = "certs/agvmon-cert.pem"
    ssl_keyfile = "certs/agvmon-key.pem"

手机需要安装并信任 certs/agvmon-ca.pem（只需一次），之后用
https://<局域网IP>:8000 打开即可调用相机。
"""

import argparse
import datetime as dt
import ipaddress
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT = Path(__file__).resolve().parent.parent


def local_ips() -> list[str]:
    """尽量收集本机局域网 IPv4 地址。"""
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            found.add(ip)
    except OSError:
        pass
    return sorted(ip for ip in found if not ip.startswith("127."))


def write_key(path: Path, key) -> None:
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )


def write_cert(path: Path, cert) -> None:
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def build_ca():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "AGVmon"),
            x509.NameAttribute(NameOID.COMMON_NAME, "AGVmon Local CA"),
        ]
    )
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    return key, cert


def load_ca(cert_path: Path, key_path: Path):
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    return key, cert


def build_server_cert(ca_key, ca_cert, ips: set[str], dns_names: set[str]):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    common_name = next(iter(sorted(ips)), socket.gethostname())
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "AGVmon"),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
    )

    san_entries = [x509.DNSName(name) for name in sorted(dns_names)]
    san_entries += [x509.IPAddress(ipaddress.ip_address(ip)) for ip in sorted(ips)]

    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=825))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    return key, cert


def main() -> int:
    parser = argparse.ArgumentParser(description="生成局域网 HTTPS 自签名证书")
    parser.add_argument("--ip", action="append", default=[], help="额外加入证书的 IP，可重复")
    parser.add_argument("--dns", action="append", default=[], help="额外加入证书的域名，可重复")
    parser.add_argument("--out-dir", default="certs", help="输出目录（默认 certs）")
    parser.add_argument("--force", action="store_true", help="重新生成 CA（已安装 CA 的设备需重装）")
    args = parser.parse_args()

    out_dir = (ROOT / args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ca_cert_path = out_dir / "agvmon-ca.pem"
    ca_key_path = out_dir / "agvmon-ca-key.pem"

    if ca_cert_path.exists() and ca_key_path.exists() and not args.force:
        ca_key, ca_cert = load_ca(ca_cert_path, ca_key_path)
        print(f"复用已有 CA：{ca_cert_path}")
    else:
        ca_key, ca_cert = build_ca()
        write_key(ca_key_path, ca_key)
        write_cert(ca_cert_path, ca_cert)
        print(f"已生成 CA：{ca_cert_path}")

    ips = {"127.0.0.1", "::1", *local_ips(), *args.ip}
    dns_names = {"localhost", socket.gethostname(), *args.dns}

    server_key, server_cert = build_server_cert(ca_key, ca_cert, ips, dns_names)

    cert_path = out_dir / "agvmon-cert.pem"
    key_path = out_dir / "agvmon-key.pem"
    write_key(key_path, server_key)
    write_cert(cert_path, server_cert)

    rel_cert = cert_path.relative_to(ROOT)
    rel_key = key_path.relative_to(ROOT)
    rel_ca = ca_cert_path.relative_to(ROOT)

    print()
    print("证书已生成：")
    print(f"  服务端证书  {rel_cert}")
    print(f"  服务端私钥  {rel_key}")
    print(f"  本地 CA     {rel_ca}   ← 手机安装并信任这个文件")
    print()
    print("在 config.toml 的 [web] 段加入：")
    print(f'  ssl_certfile = "{rel_cert.as_posix()}"')
    print(f'  ssl_keyfile = "{rel_key.as_posix()}"')
    print()
    print("重启服务后，用下面的地址打开（证书包含这些 IP）：")
    for ip in sorted(ips):
        host = f"[{ip}]" if ":" in ip else ip
        print(f"  https://{host}:8000")
    print()
    print("手机信任 CA：")
    print("  Android：设置 → 安全 → 加密与凭据 → 安装证书 → CA 证书")
    print("  iOS：把 agvmon-ca.pem 发到手机安装描述文件，再到")
    print("       设置 → 通用 → 关于本机 → 证书信任设置 里打开完全信任")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
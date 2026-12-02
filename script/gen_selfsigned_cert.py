#!/usr/bin/env python3
"""生成本地 CA + 服务端证书，用于局域网 HTTPS。

手机浏览器只有在 HTTPS（或 localhost）下才允许调用摄像头，PWA 安装也需要
HTTPS。这里生成一个本地 CA 和一张带局域网 IP 的服务器证书（也可以直接用
`agvmon cert` 调用）：

    python script/gen_selfsigned_cert.py
    python script/gen_selfsigned_cert.py --ip 192.168.1.20 --ip 10.0.0.5

然后把输出提示里的两行配置加到 config.toml 的 [web] 段并重启服务：

    ssl_certfile = "certs/agvmon-cert.pem"
    ssl_keyfile = "certs/agvmon-key.pem"

手机先打开 http://<局域网IP>:8000/ca.crt 下载并信任 CA（只需一次），
再访问 https://<局域网IP>:8443 即可调用相机（端口以 config.toml 的
[web] 段为准）。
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


def _web_ports() -> tuple[int, int]:
    """读取 config.toml 的 HTTP/HTTPS 端口，仅用于打印提示。"""
    try:
        import tomllib

        config_path = ROOT / "config.toml"
        if not config_path.exists():
            config_path = ROOT / "util" / "config.toml"
        data = tomllib.loads(config_path.read_text("utf-8"))
        web = data.get("web") or {}
        return int(web.get("port", 8000)), int(web.get("https_port", 8443))
    except Exception:
        return 8000, 8443


def generate(
    ips: list[str] | None = None,
    dns: list[str] | None = None,
    out_dir: str = "certs",
    force: bool = False,
) -> int:
    out_dir_path = (ROOT / out_dir).resolve()
    out_dir_path.mkdir(parents=True, exist_ok=True)

    ca_cert_path = out_dir_path / "agvmon-ca.pem"
    ca_key_path = out_dir_path / "agvmon-ca-key.pem"

    if ca_cert_path.exists() and ca_key_path.exists() and not force:
        ca_key, ca_cert = load_ca(ca_cert_path, ca_key_path)
        print(f"复用已有 CA：{ca_cert_path}")
    else:
        ca_key, ca_cert = build_ca()
        write_key(ca_key_path, ca_key)
        write_cert(ca_cert_path, ca_cert)
        print(f"已生成 CA：{ca_cert_path}")

    all_ips = {"127.0.0.1", "::1", *local_ips(), *(ips or [])}
    dns_names = {"localhost", socket.gethostname(), *(dns or [])}

    server_key, server_cert = build_server_cert(ca_key, ca_cert, all_ips, dns_names)

    cert_path = out_dir_path / "agvmon-cert.pem"
    key_path = out_dir_path / "agvmon-key.pem"
    write_key(key_path, server_key)
    write_cert(cert_path, server_cert)

    def _display(path: Path) -> Path:
        try:
            return path.relative_to(ROOT)
        except ValueError:
            return path

    rel_cert = _display(cert_path)
    rel_key = _display(key_path)
    rel_ca = _display(ca_cert_path)
    http_port, https_port = _web_ports()
    lan_ips = sorted(ip for ip in all_ips if ip not in ("127.0.0.1", "::1"))
    hosts = lan_ips or ["<本机IP>"]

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
    print("重启服务后，手机先下载 CA（HTTP 可访问）：")
    for ip in hosts:
        host = f"[{ip}]" if ":" in ip else ip
        print(f"  http://{host}:{http_port}/ca.crt")
    print()
    print("安装并信任 CA 后，用 HTTPS 地址打开：")
    for ip in hosts:
        host = f"[{ip}]" if ":" in ip else ip
        print(f"  https://{host}:{https_port}")
    print()
    print("手机信任 CA：")
    print("  Android：设置 → 安全 → 加密与凭据 → 安装证书 → CA 证书")
    print("  iOS：Safari 下载后到 设置 → 通用 → VPN与设备管理 安装描述文件，")
    print("       再到 设置 → 通用 → 关于本机 → 证书信任设置 打开完全信任")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="生成局域网 HTTPS 自签名证书")
    parser.add_argument("--ip", action="append", default=[], help="额外加入证书的 IP，可重复")
    parser.add_argument("--dns", action="append", default=[], help="额外加入证书的域名，可重复")
    parser.add_argument("--out-dir", default="certs", help="输出目录（默认 certs）")
    parser.add_argument("--force", action="store_true", help="重新生成 CA（已安装 CA 的设备需重装）")
    args = parser.parse_args()
    return generate(ips=args.ip, dns=args.dns, out_dir=args.out_dir, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
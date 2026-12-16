#!/usr/bin/env python3

# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026-2026 Peter Bieringer <pb@bieringer.de> with help of Mistral Vibe
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Radicale.  If not, see <http://www.gnu.org/licenses/>.

"""Generate the Radicale test certificate sets found in
radicale/tests/static (files with the "Radicale_Test" prefix).

Reproduces the two EC certificate chains used by Radicale's internal
server tests (originally created with XCA):

  Set 1 (secp224r1, base 2026-11-07 06:07:00 UTC):
      Radicale_Test_Root_CA_1_EC           (self-signed root CA, pathlen = 1)
      Radicale_Test_Sub_CA_Server_1_EC     (sub CA, pathlen = 0)
      Radicale_Test_Sub_CA_Client_1_EC     (sub CA, pathlen = 0)
      Radicale_Test_Server_1_EC            (CN=server.radicale.test, DNS SAN, IP SANs 127.0.0.1 ::1)
      Radicale_Test_Client_1_EC            (email SAN, client@radicale.test)
      Radicale_Test_Server_1_EC_expired    (valid for 1 day only)
      Radicale_Test_Client_1_EC_expired    (valid for 1 day only)

  Set 2 (prime256v1, base 2026-11-17 21:43:00 UTC):

Output files (matching the repository layout):
  <prefix>Radicale_Test_<Entity>_EC[<set>][_expired].crt  certificate
                                                       (XCA-style header)
  <prefix>Radicale_Test_<Entity>_EC[<set>].pem            private key, SEC1
                                                       "EC PRIVATE KEY"

Expired variants get only a .crt, as in the repository.

Requires:  pip install cryptography
Usage:     ./generate_radicale_test_certificates.py [-o OUTDIR] [--force]
           ./generate_radicale_test_certificates.py -o OUTDIR --keep-keys
               [-o/--keys-dir ...]
               (reuse the existing private keys, regenerate certificates)
"""

import argparse
import datetime
import ipaddress
import os
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_PREFIX = "Radicale_Test_"

O = "radicale"  # noqa:E741
OU = "test"

# Validity periods (days)
ROOT_DAYS = 30 * 365
SUB_CA_DAYS = 29 * 365
SERVER_DAYS = 24 * 365
CLIENT_DAYS = 25 * 365
EXPIRED_DAYS = 1 / 24 / 60

# Offsets (minutes) of notBefore relative to the set base time and validity
# in days, per entity. Values reproduce the original certificates.
ENTITIES = {
    1: {
        "root":           ("Radicale Test Root CA 1 EC",        0, ROOT_DAYS),
        "sub_server":     ("Radicale Test Sub CA Server 1 EC",  1, SUB_CA_DAYS),
        "sub_client":     ("Radicale Test Sub CA Client 1 EC",  2, SUB_CA_DAYS),
        "server_expired": ("Radicale Test Server 1 EC expired", 3, EXPIRED_DAYS),
        "server":         ("Radicale Test Server 1 EC",         4, SERVER_DAYS),
        "client_expired": ("Radicale Test Client 1 EC expired", 5, EXPIRED_DAYS),
        "client":         ("Radicale Test Client 1 EC",         6, CLIENT_DAYS),
    },
    2: {
        "root":           ("Radicale Test Root CA 2 EC",        0, ROOT_DAYS),
        "sub_server":     ("Radicale Test Sub CA Server 2 EC",  1, SUB_CA_DAYS),
        "sub_client":     ("Radicale Test Sub CA Client 2 EC",  2, SUB_CA_DAYS),
        "server_expired": ("Radicale Test Server 2 EC expired", 3, EXPIRED_DAYS),
        "server":         ("Radicale Test Server 2 EC",         4, SERVER_DAYS),
        "client_expired": ("Radicale Test Client 2 EC expired", 5, EXPIRED_DAYS),
        "client":         ("Radicale Test Client 2 EC",         6, CLIENT_DAYS),
    },
}

SET_BASE_UTC = {
    1: datetime.datetime(2026, 11, 7, 6, 7, 0, tzinfo=datetime.timezone.utc),
    2: datetime.datetime(2026, 11, 17, 21, 43, 0, tzinfo=datetime.timezone.utc),
}

SET_CURVE = {1: ec.SECP224R1(), 2: ec.SECP256R1()}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def rand_serial() -> int:
    """8-byte random positive serial number, as used by XCA here."""
    data = bytearray(os.urandom(8))
    data[0] &= 0x7F  # keep INTEGER positive
    if data[0] == 0:
        data[0] = 0x01
    return int.from_bytes(data, "big")


def ext(value, critical: bool = False) -> x509.Extension:
    return x509.Extension(value.oid, critical=critical, value=value)


def ca_key_usage() -> x509.KeyUsage:
    # keyCertSign + cRLSign
    return x509.KeyUsage(
        digital_signature=False, content_commitment=False,
        key_encipherment=False, data_encipherment=False,
        key_agreement=False, key_cert_sign=True, crl_sign=True,
        encipher_only=False, decipher_only=False)


def server_key_usage() -> x509.KeyUsage:
    # digitalSignature + contentCommitment + keyEncipherment + keyAgreement
    return x509.KeyUsage(
        digital_signature=True, content_commitment=True,
        key_encipherment=True, data_encipherment=False,
        key_agreement=True, key_cert_sign=False, crl_sign=False,
        encipher_only=False, decipher_only=False)


def client_key_usage() -> x509.KeyUsage:
    # digitalSignature + keyEncipherment + dataEncipherment + keyAgreement
    return x509.KeyUsage(
        digital_signature=True, content_commitment=False,
        key_encipherment=True, data_encipherment=True,
        key_agreement=True, key_cert_sign=False, crl_sign=False,
        encipher_only=False, decipher_only=False)


def name_cn(cn: str, email: str | None = None) -> x509.Name:
    attrs = [
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, O),
        x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, OU),
        x509.NameAttribute(NameOID.COMMON_NAME, cn),
    ]
    if email:
        attrs.append(x509.NameAttribute(NameOID.EMAIL_ADDRESS, email))
    return x509.Name(attrs)


def sign_cert(subject: x509.Name, public_key, issuer_cert, issuer_key,
              not_before: datetime.datetime, not_after: datetime.datetime,
              extensions: list) -> x509.Certificate:
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer_cert.subject if issuer_cert else subject)
        .public_key(public_key)
        .serial_number(rand_serial())
        .not_valid_before(not_before)
        .not_valid_after(not_after)
    )
    for e in extensions:
        builder = builder.add_extension(e.value, critical=e.critical)
    return builder.sign(issuer_key, hashes.SHA256())


def kind_to_stem(kind: str, set_no: int) -> str:
    n = "_%d" % set_no
    return {
        "root":           "Radicale_Test_Root_CA%s_EC" % n,
        "sub_server":     "Radicale_Test_Sub_CA_Server%s_EC" % n,
        "sub_client":     "Radicale_Test_Sub_CA_Client%s_EC" % n,
        "server":         "Radicale_Test_Server%s_EC" % n,
        "server_expired": "Radicale_Test_Server%s_EC_expired" % n,
        "client":         "Radicale_Test_Client%s_EC" % n,
        "client_expired": "Radicale_Test_Client%s_EC_expired" % n,
    }[kind]


# ---------------------------------------------------------------------------
# Certificate set generation
# ---------------------------------------------------------------------------

def load_key_pem(path: str) -> ec.EllipticCurvePrivateKey:
    """Load a private key from a .pem file that carries a leading
    XCA-style header comment before the PEM block."""
    with open(path, "r") as f:
        text = f.read()
    begin = text.index("-----BEGIN")
    return serialization.load_pem_private_key(
        text[begin:].encode(), password=None)


def generate_set(set_no: int, prefix: str, outdir: str,
                 base: datetime.datetime, force: bool,
                 keep_keys: bool = False, keys_dir: str | None = None
                 ) -> None:
    curve = SET_CURVE[set_no]
    spec = ENTITIES[set_no]
    keys_dir = keys_dir or outdir
    keys: dict = {}
    certs: dict = {}

    print("Set %d (%s), base %s%s" % (
        set_no, curve.name.upper(), base.strftime("%Y-%m-%d %H:%M:%S UTC"),
        ", keeping existing private keys" if keep_keys else ""))

    # Generate in dependency order; expired variants get no key file.
    for kind in ("root", "sub_server", "sub_client",
                 "server_expired", "server", "client_expired", "client"):
        display_name, offset, days = spec[kind]
        nb = base + datetime.timedelta(minutes=offset)
        na = nb + datetime.timedelta(days=days)
        key = None
        if keep_keys and not kind.endswith("_expired"):
            key_path = os.path.join(keys_dir,
                                    prefix + kind_to_stem(kind, set_no)
                                    + ".pem")
            if os.path.exists(key_path):
                key = load_key_pem(key_path)
                print("  reusing existing key %s" % os.path.basename(key_path))
        if key is None:
            key = ec.generate_private_key(curve)
        keys[kind] = key

        if kind == "root":
            subject = name_cn(display_name)
            pathlen = 1
            issuer_cert, issuer_key = None, key
            extensions = [
                ext(x509.BasicConstraints(ca=True, path_length=pathlen),
                    critical=True),
                ext(x509.SubjectKeyIdentifier.from_public_key(
                    key.public_key())),
                ext(ca_key_usage(), critical=True),
            ]
        elif kind.startswith("sub_"):
            subject = name_cn(display_name)
            pathlen = 0
            issuer_cert, issuer_key = certs["root"], keys["root"]
            extensions = [
                ext(x509.BasicConstraints(ca=True, path_length=pathlen),
                    critical=True),
                ext(x509.SubjectKeyIdentifier.from_public_key(
                    key.public_key())),
                ext(ca_key_usage(), critical=True),
            ]
        elif kind.startswith("server"):
            subject = name_cn("server.radicale.test")
            issuer_cert, issuer_key = certs["sub_server"], keys["sub_server"]
            san_names = [x509.DNSName("server.radicale.test"),
                         x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                         x509.IPAddress(ipaddress.IPv6Address("::1")),
                         ]

            extensions = [
                ext(x509.BasicConstraints(ca=False, path_length=None),
                    critical=True),
                ext(x509.SubjectKeyIdentifier.from_public_key(
                    key.public_key())),
                ext(server_key_usage(), critical=True),
                ext(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH])),
                ext(x509.SubjectAlternativeName(san_names)),
            ]
        else:  # client
            subject = name_cn(display_name, email="client@radicale.test")
            issuer_cert, issuer_key = certs["sub_client"], keys["sub_client"]
            extensions = [
                ext(x509.BasicConstraints(ca=False, path_length=None),
                    critical=True),
                ext(x509.SubjectKeyIdentifier.from_public_key(
                    key.public_key())),
                ext(client_key_usage(), critical=True),
                ext(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH])),
                ext(x509.SubjectAlternativeName(
                    [x509.RFC822Name("client@radicale.test")])),
            ]

        # AKI in XCA style: key identifier only (no issuer/serial)
        extensions.append(ext(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(
                issuer_key.public_key())))

        cert = sign_cert(subject, key.public_key(), issuer_cert, issuer_key,
                         nb, na, extensions)
        certs[kind] = cert

        stem = kind_to_stem(kind, set_no)
        crt_path = os.path.join(outdir, prefix + stem + ".crt")
        write_if_changed(crt_path, cert_pem(cert, display_name), force)
        print("  %-42s %s .. %s" % (
            stem + ".crt", nb.strftime("%Y-%m-%d %H:%M:%S"),
            na.strftime("%Y-%m-%d %H:%M:%S")))

        if not kind.endswith("_expired"):
            pem_path = os.path.join(outdir, prefix + stem + ".pem")
            write_if_changed(pem_path, key_pem(key, display_name, curve), force)


def cert_pem(cert: x509.Certificate, display_name: str) -> bytes:
    header = "XCA internal name: %s\n\n%s\n" % (
        display_name, cert.subject.rfc4514_string())
    return header.encode() + cert.public_bytes(serialization.Encoding.PEM)


def key_pem(key: ec.EllipticCurvePrivateKey, display_name: str,
            curve) -> bytes:
    bits = 224 if isinstance(curve, ec.SECP224R1) else 256
    header = "XCA internal name: %s\n\n%d bit EC\n" % (display_name, bits)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,  # SEC1 "EC PRIVATE KEY"
        serialization.NoEncryption())
    return header.encode() + pem


def write_if_changed(path: str, data: bytes, force: bool) -> None:
    if os.path.exists(path):
        with open(path, "rb") as f:
            if f.read() == data:
                return
        if not force:
            sys.exit("error: %s exists (use --force to overwrite)" % path)
    with open(path, "wb") as f:
        f.write(data)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the Radicale_Test_* EC certificate sets "
                    "(requires the 'cryptography' package).")
    parser.add_argument("-o", "--out-dir", default=".",
                        help="output directory (default: current directory)")
    parser.add_argument("--prefix", default=DEFAULT_PREFIX,
                        help="file name prefix (default: %r)" % DEFAULT_PREFIX)
    parser.add_argument("--force", action="store_true",
                        help="overwrite existing files")
    parser.add_argument("--keep-keys", action="store_true",
                        help="reuse existing private keys instead of "
                             "generating new ones (certificates are "
                             "regenerated with fresh serials/validity)")
    parser.add_argument("--keys-dir",
                        help="directory to read existing .pem keys from "
                             "(default: same as --out-dir); requires "
                             "--keep-keys")
    parser.add_argument("--set1-base",
                        help="override set 1 base time, UTC 'YYYY-MM-DD HH:MM:SS'")
    parser.add_argument("--set2-base",
                        help="override set 2 base time, UTC 'YYYY-MM-DD HH:MM:SS'")
    args = parser.parse_args()

    bases = dict(SET_BASE_UTC)
    for no, arg in ((1, args.set1_base), (2, args.set2_base)):
        if arg:
            bases[no] = datetime.datetime.strptime(
                arg, "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)

    os.makedirs(args.out_dir, exist_ok=True)
    if args.keys_dir and not args.keep_keys:
        parser.error("--keys-dir requires --keep-keys")
    generate_set(1, args.prefix, args.out_dir, bases[1], args.force,
                 keep_keys=args.keep_keys, keys_dir=args.keys_dir)
    generate_set(2, args.prefix, args.out_dir, bases[2], args.force,
                 keep_keys=args.keep_keys, keys_dir=args.keys_dir)
    print("done.")


if __name__ == "__main__":
    main()

"""Ce que l'hôte donne à ses invités : l'adresse de leur page, le code et le QR code."""
import ipaddress
import re
import urllib.parse

import qr

PAGE = "/soiree"


def invite(host, port, code, hostname="localhost"):
    """`host` est l'en-tête Host de la requête de l'hôte ; `port` et `hostname`, ceux du serveur."""
    url = page_url(host, port, hostname)
    return {"code": code, "url": url, "qr": qr.svg(f"{url}?code={urllib.parse.quote(code)}")}


def page_url(host, port, hostname):
    """L'adresse par laquelle l'hôte est venu marche aussi pour ses invités, sauf « localhost » ou 0.0.0.0."""
    asked = re.fullmatch(r"([\w.-]+|\[[0-9A-Fa-f:.]+\])(:\d+)?", host or "", re.ASCII)
    if not asked or _only_here(asked[1]):
        # Le nom qu'annonce Raspberry Pi OS sur le réseau local (Avahi).
        name = hostname if "." in hostname else f"{hostname}.local"
        host = name + ((asked[2] or "") if asked else f":{port}")
    return f"http://{host}{PAGE}"


def _only_here(name):
    name = name.strip("[]").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(name)
        return address.is_loopback or address.is_unspecified  # 0.0.0.0, que le serveur affiche au démarrage
    except ValueError:
        return False  # un nom

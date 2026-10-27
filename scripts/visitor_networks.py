"""Where a public-site visitor connects from, worked out on this server.

Used by scripts/market_log_visitors.py (the Readers tab) and the Monday
visitor email. Each lookup reads two free DB-IP databases stored locally,
so no address is sent to an outside service, and only the counts are kept.

- Country and region, from DB-IP's country database.
- Automated: a visit from a cloud or hosting network, or from China or Hong
  Kong, is counted apart from people. On aisocnews.com these were 45% of
  logged visits in 13-26 Oct 2026; the page script, which needs a real mouse
  or touch, counts about half the log figure too. Cloudflare is not treated
  as hosting, because its WARP app carries ordinary people.
- Work network: the visit came through a corporate security gateway such as
  Zscaler or Netskope, which companies route their staff's browsing through.
- Device: desktop or mobile, from the browser string.

The databases are refreshed monthly by scripts/update_geo_db.sh into
GEO_DIR. DB-IP Lite is licensed CC BY 4.0, so reports credit "IP
geolocation by DB-IP" (https://db-ip.com).
"""

import os
import re
from functools import lru_cache

GEO_DIR = os.getenv("AUNOO_GEO_DIR", "/var/lib/aunoo-geo")
COUNTRY_DB = os.path.join(GEO_DIR, "dbip-country-lite.mmdb")
ASN_DB = os.path.join(GEO_DIR, "dbip-asn-lite.mmdb")
CREDIT = "IP geolocation by DB-IP (db-ip.com)"

_HOSTING = re.compile(
    r"Google LLC|Amazon|DigitalOcean|Tencent|Alibaba|Constant Company|Nebius|WHG|Huawei|"
    r"Censys|Datacamp|HostRoyale|Tier 4|Griya|Cyberology|Fastly|OVH|Hetzner|Linode|Akamai|"
    r"M247|Leaseweb|Contabo|Oracle|Hosting|Server|Cloud|Colo|Data ?Cent|VPS|Choopa|IONOS|"
    r"Scaleway|Microsoft Corporation|Hurricane Electric|Psychz|Vultr|Kamatera|GTHost|"
    r"Shodan|ReliableSite|QuadraNet|Sharktech", re.I)
_NOT_HOSTING = re.compile(r"Cloudflare", re.I)
_GATEWAY = re.compile(
    r"Zscaler|Netskope|Forcepoint|Menlo Security|iboss|Cato Networks|Skyhigh|"
    r"Cisco OpenDNS|Umbrella|Versa Networks", re.I)
# Palo Alto Networks is in neither list: its network carries both Prisma Access
# users and its Xpanse internet scanner, and the name does not say which.
_MOBILE = re.compile(r"Mobi|Android|iPhone|iPad|iPod", re.I)

_NORTH_AMERICA = {"US", "CA"}
_MIDDLE_EAST = {"AE", "SA", "IL", "QA", "KW", "BH", "OM", "JO", "TR", "EG", "IR", "IQ", "LB",
                "SY", "YE", "PS", "CY"}
REGIONS = ("North America", "Europe (incl. UK)", "Asia Pacific", "Middle East",
           "Latin America", "Africa", "Unknown")


class _Missing:
    def get(self, _ip):
        return None


@lru_cache(maxsize=1)
def _readers():
    try:
        import maxminddb
        return maxminddb.open_database(COUNTRY_DB), maxminddb.open_database(ASN_DB)
    except Exception:  # noqa: BLE001 — no databases: everything reads Unknown
        return _Missing(), _Missing()


def available() -> bool:
    return not isinstance(_readers()[0], _Missing)


def region_of(iso: str, continent: str) -> str:
    if iso in _NORTH_AMERICA:
        return "North America"
    if iso in _MIDDLE_EAST:
        return "Middle East"
    if continent == "EU":
        return "Europe (incl. UK)"
    if continent in ("AS", "OC"):
        return "Asia Pacific"
    if continent in ("NA", "SA"):
        return "Latin America"
    if continent == "AF":
        return "Africa"
    return "Unknown"


@lru_cache(maxsize=50000)
def lookup(ip: str) -> dict:
    """{country, region, network, automated (reason or None), gateway}."""
    cdb, adb = _readers()
    try:
        c = cdb.get(ip) or {}
        a = adb.get(ip) or {}
    except ValueError:  # not an address
        c, a = {}, {}
    iso = ((c.get("country") or {}).get("iso_code") or "")
    cont = ((c.get("continent") or {}).get("code") or "")
    net = a.get("autonomous_system_organization") or ""
    automated = None
    if net and _HOSTING.search(net) and not _NOT_HOSTING.search(net) and not _GATEWAY.search(net):
        automated = "Cloud and hosting networks"
    elif iso in ("CN", "HK"):
        automated = "China and Hong Kong networks"
    return {"country": iso or "??", "region": region_of(iso, cont) if iso else "Unknown",
            "network": net, "automated": automated, "gateway": bool(net and _GATEWAY.search(net))}


def device_of(user_agent: str) -> str:
    return "mobile" if _MOBILE.search(user_agent or "") else "desktop"

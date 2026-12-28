"""Which Arch User Repository AppInstall talks to: VAUR (default) or the classic AUR.

VAUR (https://vaur.butterfly.so) is a drop-in AUR replacement that only publishes packages reviewed by AI
models. It speaks the same RPC and PKGBUILD URLs as the AUR; its git remote is a "dumb" HTTP one, so a
shallow clone (--depth) does not work against it.
"""
import json
import os
from urllib.parse import quote

SOURCES = {
    "vaur": "https://vaur.butterfly.so",
    "aur": "https://aur.archlinux.org",
}
DEFAULT_SOURCE = "vaur"
_CONFIGS = (os.path.expanduser("~/.config/appinstall/config.json"), "/etc/appinstall/config.json")
_USER_CONFIG = _CONFIGS[0]


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _value(key):
    for path in _CONFIGS:
        data = _read(path)
        if key in data:
            return data[key]
    return None


def get_source():
    value = _value("aur_source")
    return value if value in SOURCES else DEFAULT_SOURCE


def _save(key, value):
    data = _read(_USER_CONFIG)
    data[key] = value
    os.makedirs(os.path.dirname(_USER_CONFIG), exist_ok=True)
    with open(_USER_CONFIG, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def set_source(name):
    if name not in SOURCES:
        raise ValueError(f"unknown AUR source: {name}")
    _save("aur_source", name)


def is_vaur():
    return get_source() == "vaur"


def notice_pending():
    """The one-time 'AppInstall now uses VAUR' message has not been shown yet."""
    return not _value("vaur_notice_seen")


def mark_notice_seen():
    _save("vaur_notice_seen", True)


def base_url():
    return SOURCES[get_source()]


def rpc_url(kind, arg):
    return f"{base_url()}/rpc/v5/{kind}/{quote(arg, safe='')}"


def pkgbuild_url(package):
    return f"{base_url()}/cgit/aur.git/plain/PKGBUILD?h={quote(package, safe='')}"


def git_url(package):
    return f"{base_url()}/{package}.git"


def clone_depth_args():
    """VAUR's git remote does not support shallow clones; the AUR does."""
    return [] if is_vaur() else ["--depth", "1"]

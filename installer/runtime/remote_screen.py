from __future__ import annotations

import re

from . import vo_services
from .static_build import FLUIDD, VALVE_OIL_UI
from .errors import InstallerError
from .naming import earlier_marker


# The Fluidd Printer screen card connects through nginx to a package-owned screen service, which runs
# `vo-services remote-screen` (vo_services.py). Releases before it moved into vo-services ran it from SERVER_FILE with
# Moonraker's virtualenv, for Pillow; install and update remove the package's copy, and leave one an operator changed,
# which nothing runs.
UNIT_OPERATION = "remote_screen_unit"
SERVER_OPERATION = "remote_screen_server"
NGINX_OPERATION = "remote_screen_nginx"
UNIT = "vo-remote-screen.service"
UNIT_FILE = f"/etc/systemd/system/{UNIT}"
SERVER_FILE = "/usr/local/lib/vo_remote_screen.py"
SERVER_LABEL = "Valve Oil vo_remote_screen.py"
# Changed only while the package's vo-services is in place, so the screen never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({UNIT_OPERATION, SERVER_OPERATION})
# The site operation also serves the package Fluidd build in place of QIDI's bundle, and Valve Oil UI; the operation
# keeps its original ID.
NGINX_SITE = "/etc/nginx/sites-available/fluidd"
# The Q2's site names QIDI's Fluidd through /home/mks, its link to /home/qidi.
QIDI_FLUIDD_ROOTS = ("/home/qidi/fluidd", "/home/mks/fluidd")
NGINX_QIDI_ROOTS = tuple(f"\n    root {root};\n" for root in QIDI_FLUIDD_ROOTS)
NGINX_BUILD_ROOT = f"\n    root {FLUIDD.destination};\n"
# With Valve Oil UI served, it is the site's root and the package Fluidd moves to /fluidd/.
NGINX_UI_ROOT = f"\n    root {VALVE_OIL_UI.destination};\n"
NGINX_FLUIDD_ALIAS = f"\n        alias {FLUIDD.destination}/;\n"
# Where releases before 26.11.22.3 installed the package Fluidd.
EARLIER_NGINX_BUILD_ROOT = "\n    root /home/qidi/tltg-fluidd;\n"
# The package Fluidd ships a gzip copy of each text asset, so nginx sends it instead of compressing every request.
NGINX_GZIP_STATIC = "    gzip_static on;\n"
# Package-created files start with a marker line so later package versions replace earlier ones.
SERVER_MARKER = "# vo:remote-screen-server\n"
UNIT_MARKER = "# vo:remote-screen-unit\n"

# Restarting the unit without the program, before install or after restore, is a clean no-op.
UNIT_CONTENT = UNIT_MARKER + f"""\
# Serves the touchscreen to the Fluidd Printer screen card. Installed by Valve Oil.
[Unit]
Description=Valve Oil printer screen for Fluidd
After=network.target
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=simple
User=qidi
SupplementaryGroups=video input
ExecStart={vo_services.command("remote-screen")}
Restart=on-failure
RestartSec=10
Nice=10
# Off Klipper's CPUs, where QIDI's tuning script used to put it when it ran from moonraker-env.
CPUAffinity=0
CPUQuota=60%
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
"""

NGINX_START = "    # vo:remote-screen\n"
NGINX_END = "    # /vo:remote-screen\n"
# The package's routes in the Fluidd site: the Printer screen card, the Add-ons settings, the Valve Oil status service
# (status_service), the filament library (filaments_service), the notifications (notify_service), the network share
# (shares_service), and the SSH console (ssh_console). Moonraker authorizes each connection: trusted client addresses, or
# the card's one-shot token. Each earlier form of the block sits between the same markers, or their earlier names, and is
# replaced whole.
NGINX_BLOCK = NGINX_START + """\
    location /vo-remote-screen/ {
        set $vo_remote_screen_token $arg_token;
        auth_request /vo-remote-screen-auth;
        proxy_pass http://127.0.0.1:7130/;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $http_host;
        proxy_buffering off;
        proxy_read_timeout 60s;
        access_log off;
    }

    location = /vo-remote-screen-auth {
        internal;
        proxy_pass http://apiserver/access/user?token=$vo_remote_screen_token;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Upgrade "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # Fluidd's Add-ons settings. Moonraker authorizes each request: trusted client addresses or Fluidd's login.
    location /vo-addons/ {
        auth_request /vo-addons-auth;
        proxy_pass http://127.0.0.1:7131/;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_read_timeout 150s;
        client_max_body_size 4k;
        access_log off;
    }

    location = /vo-addons-auth {
        internal;
        # The subrequest would otherwise keep the client's method, and POST /access/user creates a Moonraker user.
        proxy_method GET;
        proxy_pass http://apiserver/access/user?token=$arg_token;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # The Valve Oil section of Fluidd and Valve Oil UI, authorized as the Add-ons settings are, and Valve Oil UI's live
    # accelerometer view, a WebSocket that pings within the read timeout.
    location /vo-status/ {
        auth_request /vo-status-auth;
        proxy_pass http://127.0.0.1:7133/;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $http_host;
        proxy_read_timeout 60s;
        client_max_body_size 1k;
        access_log off;
    }

    location = /vo-status-auth {
        internal;
        # The subrequest would otherwise keep the client's method, and POST /access/user creates a Moonraker user.
        proxy_method GET;
        proxy_pass http://apiserver/access/user?token=$arg_token;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Upgrade "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # Valve Oil's filament library (filaments_service) for Valve Oil UI and Valve Oil's Fluidd, authorized as the
    # Add-ons settings are.
    location /vo-filaments/ {
        auth_request /vo-filaments-auth;
        proxy_pass http://127.0.0.1:7135/;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_read_timeout 60s;
        client_max_body_size 64k;
        access_log off;
    }

    location = /vo-filaments-auth {
        internal;
        # The subrequest would otherwise keep the client's method, and POST /access/user creates a Moonraker user.
        proxy_method GET;
        proxy_pass http://apiserver/access/user?token=$arg_token;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # Valve Oil UI's notification settings (notify_service), authorized as the Add-ons settings are. A first use unpacks
    # Apprise, and a test message waits for the service it goes to.
    location /vo-notify/ {
        auth_request /vo-notify-auth;
        proxy_pass http://127.0.0.1:7136/;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_read_timeout 180s;
        client_max_body_size 16k;
        access_log off;
    }

    location = /vo-notify-auth {
        internal;
        # The subrequest would otherwise keep the client's method, and POST /access/user creates a Moonraker user.
        proxy_method GET;
        proxy_pass http://apiserver/access/user?token=$arg_token;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # Valve Oil UI's network share (shares_service), authorized as the Add-ons settings are. A listing can wait 20 s for
    # its turn and 20 s for the server.
    location /vo-shares/ {
        auth_request /vo-shares-auth;
        proxy_pass http://127.0.0.1:7139/;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_read_timeout 60s;
        client_max_body_size 16k;
        access_log off;
    }

    location = /vo-shares-auth {
        internal;
        # The subrequest would otherwise keep the client's method, and POST /access/user creates a Moonraker user.
        proxy_method GET;
        proxy_pass http://apiserver/access/user?token=$arg_token;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # Valve Oil UI's SSH console (ssh_console), authorized as the Printer screen is; the service asks for the password.
    location /vo-ssh-console/ {
        set $vo_ssh_console_token $arg_token;
        auth_request /vo-ssh-console-auth;
        proxy_pass http://127.0.0.1:7134/;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $http_host;
        proxy_buffering off;
        proxy_read_timeout 60s;
        access_log off;
    }

    location = /vo-ssh-console-auth {
        internal;
        proxy_pass http://apiserver/access/user?token=$vo_ssh_console_token;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Upgrade "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # The Printer screen route's name before 26.12.03.2, which earlier Fluidd builds, QIDI's Fluidd with an earlier
    # card, and Valve Oil UI pages loaded before an update still use.
    location /vo-screen/ {
        rewrite ^/vo-screen/(.*)$ /vo-remote-screen/$1 last;
    }

    # The same routes under the names releases before 26.11.22.3 used, for pages loaded before an update.
    location /tltg-screen/ {
        rewrite ^/tltg-screen/(.*)$ /vo-remote-screen/$1 last;
    }

    location /tltg-addons/ {
        rewrite ^/tltg-addons/(.*)$ /vo-addons/$1 last;
    }

    location /tltg-status/ {
        rewrite ^/tltg-status/(.*)$ /vo-status/$1 last;
    }
""" + NGINX_END
NGINX_ANCHOR = "\n    location /webcam/ {\n"
# The Printer screen route under each name it has had. A site without the block that already routes one of them isn't
# QIDI's.
SCREEN_ROUTES = ("/vo-remote-screen", "/vo-screen", "/tltg-screen")
NGINX_PREVIOUS = re.compile(
    "|".join(
        re.escape(start.rstrip("\n")) + r"\r?\n.*?" + re.escape(end.rstrip("\n")) + r"\r?\n"
        for start, end in ((NGINX_START, NGINX_END), (earlier_marker(NGINX_START), earlier_marker(NGINX_END)))
    ),
    re.DOTALL,
)

NGINX_UI_START = "    # vo:valve-oil-ui\n"
NGINX_UI_END = "    # /vo:valve-oil-ui\n"
# Valve Oil UI is answered at the site's root, whose root line the patch points at its build, and at /valve-oil/, where
# releases before 26.12.06.1 served it. Fluidd moves to /fluidd/. Both use hash routing, so neither needs a fallback.
# Their pages and Valve Oil UI's version file are never cached, so open tabs pick up an update; QIDI's site already
# disables caching for /index.html. Both builds name every file in assets/ for its content, so browsers keep those
# without asking again, and a name the build doesn't have is a 404 rather than QIDI's fallback to the page, which a tab
# left open across an update would take for a script. The build's sw.js at the root retires the service worker Fluidd
# registered there.
NGINX_ASSETS_CACHE = '        add_header Cache-Control "public, max-age=31536000, immutable";\n'
NGINX_UI_BLOCK = NGINX_UI_START + f"""\
    location = /version.json {{
        add_header Cache-Control "no-store";
    }}

    location ^~ /assets/ {{
        try_files $uri =404;
{NGINX_ASSETS_CACHE}\
    }}

    location = /fluidd {{
        # A relative redirect keeps the port and any proxy in front of the printer.
        absolute_redirect off;
        return 301 /fluidd/;
    }}

    location = /fluidd/index.html {{
        alias {FLUIDD.destination}/index.html;
        add_header Cache-Control "no-store";
    }}

    location ^~ /fluidd/assets/ {{
        alias {FLUIDD.destination}/assets/;
{NGINX_ASSETS_CACHE}\
    }}

    # /fluidd/ itself is answered through index by the index.html location above.
    location ^~ /fluidd/ {{
        alias {FLUIDD.destination}/;
        index index.html;
    }}

    location = /valve-oil {{
        absolute_redirect off;
        return 301 /valve-oil/;
    }}

    location = /valve-oil/index.html {{
        alias {VALVE_OIL_UI.destination}/index.html;
        add_header Cache-Control "no-store";
    }}

    location = /valve-oil/version.json {{
        alias {VALVE_OIL_UI.destination}/version.json;
        add_header Cache-Control "no-store";
    }}

    location ^~ /valve-oil/assets/ {{
        alias {VALVE_OIL_UI.destination}/assets/;
{NGINX_ASSETS_CACHE}\
    }}

    location ^~ /valve-oil/ {{
        alias {VALVE_OIL_UI.destination}/;
        index index.html;
    }}
""" + NGINX_UI_END
# The block and the blank line after it.
NGINX_UI_PREVIOUS = re.compile(
    "|".join(
        re.escape(start.rstrip("\n")) + r"\r?\n.*?" + re.escape(end.rstrip("\n")) + r"\r?\n(?:\r?\n)?"
        for start, end in ((NGINX_UI_START, NGINX_UI_END), (earlier_marker(NGINX_UI_START), earlier_marker(NGINX_UI_END)))
    ),
    re.DOTALL,
)


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or current.startswith(marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patch_server(current: str) -> str:
    """The earlier releases' Python file goes: "" for the package's copy, which is removed, and any other is refused."""
    return _patch_created(current, "", SERVER_MARKER, SERVER_FILE)


def patch_unit(current: str) -> str:
    return _patch_created(current, UNIT_CONTENT, UNIT_MARKER, UNIT_FILE)


def serves_fluidd_build(text: str) -> bool:
    return any(form.replace("\n", newline) in text for form in (NGINX_BUILD_ROOT, NGINX_FLUIDD_ALIAS) for newline in ("\n", "\r\n"))


def serves_valve_oil_ui(text: str) -> bool:
    return NGINX_UI_START.rstrip("\n") in text


def patch_nginx_site(text: str, *, valve_oil_ui: bool = False) -> str:
    """Serve the package Fluidd and the Printer screen route, and with valve_oil_ui set, Valve Oil UI at the root and
    /valve-oil/ with the package Fluidd at /fluidd/."""
    # QIDI ships the site with CRLF line endings; changes use the file's own.
    newline = "\r\n" if "\r\n" in text else "\n"
    build_root = NGINX_BUILD_ROOT.replace("\n", newline)
    ui_root = NGINX_UI_ROOT.replace("\n", newline)
    previous = NGINX_UI_PREVIOUS.findall(text)
    if len(previous) > 1:
        raise InstallerError("Fluidd nginx site does not match the reviewed QIDI source; preserving it.")
    if previous:
        text = text.replace(previous[0], "", 1)
        # The site goes back to serving the package Fluidd at its root, as releases before 26.12.06.1 left it.
        if text.count(ui_root) == 1:
            text = text.replace(ui_root, build_root, 1)
    if "/valve-oil" in text or ui_root in text:
        raise InstallerError("Fluidd nginx site does not match the reviewed QIDI source; preserving it.")
    text = _patch_fluidd_and_screen(text, newline)
    if valve_oil_ui:
        # Valve Oil UI's routes go just before the Printer screen route.
        start = NGINX_START.replace("\n", newline)
        text = text.replace(start, NGINX_UI_BLOCK.replace("\n", newline) + newline + start, 1)
        text = text.replace(build_root, ui_root, 1)
    return text


def _patch_fluidd_and_screen(text: str, newline: str) -> str:
    # The route goes before QIDI's first webcam location and reuses its Moonraker upstream and upgrade map.
    qidi_roots = [root.replace("\n", newline) for root in NGINX_QIDI_ROOTS]
    build_root = NGINX_BUILD_ROOT.replace("\n", newline)
    # A site an earlier release patched serves the package Fluidd from its earlier folder.
    text = text.replace(EARLIER_NGINX_BUILD_ROOT.replace("\n", newline), build_root)
    roots = (*qidi_roots, build_root)
    # Counted without the trailing newline too, which two adjacent root lines would share.
    if sum(text.count(root) for root in roots) != 1 or sum(text.count(root.rstrip(newline)) for root in roots) != 1:
        raise InstallerError("Fluidd nginx site does not match the reviewed QIDI source; preserving it.")
    served = build_root + NGINX_GZIP_STATIC.replace("\n", newline)
    if served not in text:
        for qidi_root in qidi_roots:
            text = text.replace(qidi_root, build_root, 1)
        text = text.replace(build_root, served, 1)
    block = NGINX_BLOCK.replace("\n", newline)
    previous = NGINX_PREVIOUS.findall(text)
    if len(previous) == 1:
        return text.replace(previous[0], block, 1)
    anchor = NGINX_ANCHOR.replace("\n", newline)
    if (
        not previous
        and text.count(anchor) == 1
        and not any(route in text for route in SCREEN_ROUTES)
        and "proxy_pass http://apiserver/websocket;" in text
        and "$connection_upgrade" in text
    ):
        return text.replace(anchor, newline + block + anchor, 1)
    raise InstallerError("Fluidd nginx site does not match the reviewed QIDI source; preserving it.")

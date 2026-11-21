"""Render a document to a branded PDF ("Briefpapier") via the headless Chromium already in the image.

No new runtime dependency beyond python-markdown: Chromium (for the virtual browser) and the ``websockets``
client (via uvicorn[standard]) are present. We build a self-contained HTML page (logo embedded as a data URI),
drive a short-lived headless Chromium over the DevTools protocol and let it print to PDF with a repeating
letterhead header and a footer carrying the branding footer text and page numbers.
"""
import asyncio
import base64
import html
import json
import re
import shutil
import socket
import subprocess
import tempfile
import urllib.request
from datetime import datetime, timezone

import markdown as md_lib

CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser") or "chromium"
_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp",
         "svg": "image/svg+xml", "gif": "image/gif", "ico": "image/x-icon"}
# one Chromium at a time – printing is server-side and rare; serialising keeps memory predictable
_lock = asyncio.Lock()


def _logo_data_uri() -> str | None:
    """Light logo as a data: URI (PDF is printed on white); None if no logo is configured."""
    from ..routers.branding import BRANDING_DIR, branding  # lazy: avoid import cycles at startup
    files = branding().get("files") or {}
    name = files.get("logo") or files.get("logo_dark")
    if not name:
        return None
    path = BRANDING_DIR / name
    if not path.is_file():
        return None
    mime = _MIME.get(name.rsplit(".", 1)[-1].lower(), "image/png")
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()


def _fmt(dt) -> str:
    if not isinstance(dt, datetime):
        return ""
    if dt.tzinfo:
        dt = dt.astimezone()
    return dt.strftime("%d.%m.%Y")


def _body_html(doc, customer_name: str | None, accent: str, company: str) -> str:
    """The printed page body: title block + rendered content."""
    if doc.format == "markdown":
        content = md_lib.markdown(doc.content or "", extensions=["extra", "sane_lists", "nl2br"])
    else:
        content = "<pre class='txt'>" + html.escape(doc.content or "") + "</pre>"
    meta = []
    if doc.created:
        meta.append(f"Erstellt: {_fmt(doc.created)}" + (f" von {html.escape(doc.created_by)}" if doc.created_by else ""))
    if doc.updated:
        meta.append(f"Stand: {_fmt(doc.updated)}" + (f" von {html.escape(doc.updated_by)}" if doc.updated_by else ""))
    meta.append(f"Version {doc.version}")
    badges = []
    if customer_name:
        badges.append(f"<span class='badge'>{html.escape(customer_name)}</span>")
    if doc.folder:
        badges.append(f"<span class='badge'>{html.escape(doc.folder)}</span>")
    return f"""
    <div class="titleblock">
      <div class="eyebrow">{html.escape(company)}</div>
      <h1 class="doctitle">{html.escape(doc.title)}</h1>
      <div class="badges">{''.join(badges)}</div>
      <div class="meta">{' &middot; '.join(meta)}</div>
    </div>
    <article class="md">{content}</article>
    """


def _page_html(body: str, accent: str) -> str:
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; }}
  html, body {{ margin: 0; padding: 0; }}
  body {{ font: 11pt/1.55 "Liberation Sans", "Noto Sans", Arial, sans-serif; color: #1f2430; }}
  .titleblock {{ border-bottom: 2.5px solid {accent}; padding-bottom: 10px; margin-bottom: 20px; }}
  .eyebrow {{ font-size: 9.5pt; letter-spacing: .08em; text-transform: uppercase; color: {accent}; font-weight: 700; }}
  .doctitle {{ font-size: 21pt; line-height: 1.2; margin: 4px 0 8px; color: #141821; }}
  .badges {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .badge {{ display: inline-block; font-size: 8.5pt; background: #eef1f6; color: #3a414f; border: 1px solid #dfe3eb;
            border-radius: 999px; padding: 2px 10px; }}
  .meta {{ font-size: 8.5pt; color: #8a909c; margin-top: 8px; }}
  .md {{ word-wrap: break-word; }}
  .md h1, .md h2, .md h3, .md h4 {{ color: #141821; line-height: 1.25; margin: 1.1em 0 .4em; }}
  .md h1 {{ font-size: 17pt; border-bottom: 1px solid #e6e9ef; padding-bottom: 3px; }}
  .md h2 {{ font-size: 14pt; color: {accent}; }}
  .md h3 {{ font-size: 12pt; }}
  .md p {{ margin: .5em 0; }}
  .md a {{ color: {accent}; text-decoration: none; }}
  .md ul, .md ol {{ margin: .5em 0; padding-left: 1.4em; }}
  .md li {{ margin: .2em 0; }}
  .md blockquote {{ margin: .8em 0; padding: 2px 14px; border-left: 3px solid {accent}; color: #555b67; background: #f7f8fb; }}
  .md code {{ font-family: "Liberation Mono", monospace; font-size: 9.5pt; background: #f1f3f7; padding: 1px 5px; border-radius: 4px; }}
  .md pre {{ background: #f6f8fa; border: 1px solid #e6e9ef; border-radius: 8px; padding: 12px; overflow: hidden;
             white-space: pre-wrap; word-break: break-word; }}
  .md pre code {{ background: none; padding: 0; }}
  .md table {{ border-collapse: collapse; width: 100%; margin: .8em 0; font-size: 10pt; }}
  .md th, .md td {{ border: 1px solid #dfe3eb; padding: 6px 10px; text-align: left; vertical-align: top; }}
  .md th {{ background: #f2f4f8; }}
  .md img {{ max-width: 100%; }}
  .md hr {{ border: none; border-top: 1px solid #e6e9ef; margin: 1.2em 0; }}
  pre.txt {{ font-family: "Liberation Mono", monospace; font-size: 10pt; white-space: pre-wrap; word-break: break-word; }}
  .md > *:first-child {{ margin-top: 0; }}
</style></head><body>{body}</body></html>"""


def _header_footer(logo: str | None, company: str, customer_name: str | None, footer: str) -> tuple[str, str]:
    left = ""
    if logo:
        left += f"<img src='{logo}' style='height:13px;width:auto;vertical-align:middle'>"
    if company:
        left += f"<b style='margin-left:6px'>{html.escape(company)}</b>"
    right = html.escape(customer_name) if customer_name else ""
    header = (f"<div style='font-size:8px;width:100%;padding:0 1.4cm;box-sizing:border-box;color:#5a6472;"
              f"display:flex;align-items:center;justify-content:space-between'>"
              f"<span style='display:flex;align-items:center'>{left}</span><span>{right}</span></div>")
    foot_left = html.escape(footer) if footer else ""
    footer_t = (f"<div style='font-size:7.5px;width:100%;padding:0 1.4cm;box-sizing:border-box;color:#98a0ad;"
                f"display:flex;align-items:center;justify-content:space-between'>"
                f"<span>{foot_left}</span>"
                f"<span>Seite <span class='pageNumber'></span> / <span class='totalPages'></span></span></div>")
    return header, footer_t


async def _render(page_html: str, header: str, footer: str) -> bytes:
    """Drive a throwaway headless Chromium over CDP and return the printed PDF bytes."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    profile = tempfile.mkdtemp(prefix="itm-pdf-")
    proc = await asyncio.create_subprocess_exec(
        CHROMIUM, "--headless=new", f"--remote-debugging-port={port}", "--no-sandbox", "--disable-gpu",
        "--disable-dev-shm-usage", "--blink-settings=scriptEnabled=false", "--no-first-run",
        f"--user-data-dir={profile}", "about:blank",
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    loop = asyncio.get_running_loop()

    def _version():
        return json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1))

    try:
        ver = None
        for _ in range(100):
            try:
                ver = await loop.run_in_executor(None, _version)
                break
            except Exception:  # noqa: BLE001 – browser not up yet
                await asyncio.sleep(0.1)
        if not ver:
            raise RuntimeError("Chromium startete nicht")
        import websockets
        async with websockets.connect(ver["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024) as ws:
            counter = {"i": 0}

            async def cmd(method, params=None, session=None):
                counter["i"] += 1
                mid = counter["i"]
                msg = {"id": mid, "method": method, "params": params or {}}
                if session:
                    msg["sessionId"] = session
                await ws.send(json.dumps(msg))
                while True:
                    reply = json.loads(await ws.recv())
                    if reply.get("id") == mid:
                        if "error" in reply:
                            raise RuntimeError(reply["error"].get("message", method))
                        return reply["result"]

            target = await cmd("Target.createTarget", {"url": "about:blank"})
            attached = await cmd("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True})
            sid = attached["sessionId"]
            await cmd("Page.enable", session=sid)
            url = "data:text/html;base64," + base64.b64encode(page_html.encode()).decode()
            await cmd("Page.navigate", {"url": url}, session=sid)
            await asyncio.sleep(0.6)  # let layout/fonts settle (JS is disabled)
            res = await cmd("Page.printToPDF", {
                "printBackground": True, "preferCSSPageSize": False,
                "paperWidth": 8.27, "paperHeight": 11.69,  # A4
                "marginTop": 0.95, "marginBottom": 0.7, "marginLeft": 0.65, "marginRight": 0.65,
                "displayHeaderFooter": True, "headerTemplate": header, "footerTemplate": footer,
            }, session=sid)
            return base64.b64decode(res["data"])
    finally:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=5)
        except Exception:  # noqa: BLE001
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)


async def document_pdf(doc, customer_name: str | None) -> bytes:
    """Render one document to a branded PDF. Serialised and time-boxed."""
    from ..routers.branding import branding
    b = branding()
    accent = b.get("accent") if _HEX.match(b.get("accent") or "") else "#3b82f6"
    company = (b.get("name") or "IT-Manager").strip()
    footer = (b.get("footer") or "").strip()
    logo = _logo_data_uri()
    body = _body_html(doc, customer_name, accent, company)
    page = _page_html(body, accent)
    header, footer_t = _header_footer(logo, company, customer_name, footer)
    async with _lock:
        return await asyncio.wait_for(_render(page, header, footer_t), timeout=60)

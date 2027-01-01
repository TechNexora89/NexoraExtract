"""Bounded, public HTTP(S) extraction; no browser, login, or evasion."""
import csv
import http.client
import io
import ipaddress
import json
import re
import socket
import ssl
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, urljoin
from urllib.robotparser import RobotFileParser
from lxml import html, etree

AGENT = "NexoraExtract/1.0 (+local user-controlled data extraction)"
MAX_BYTES = 2_000_000
MAX_ROWS = 1000
DEFAULT_FIELDS = {
    "name": ".//h3/a/@title | .//h3/a/text()",
    "price": ".//*[contains(concat(' ',normalize-space(@class),' '),' price_color ')]/text()",
    "availability": ".//*[contains(concat(' ',normalize-space(@class),' '),' availability ')]",
    "url": ".//h3/a/@href"
}
DEFAULT_CARD = "//article[contains(concat(' ',normalize-space(@class),' '),' product_pod ')]"

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def normalize(value):
    if hasattr(value, "text_content"):
        value = value.text_content()
    return " ".join(str(value).split())[:500]

def parse_price(text):
    # Treat comma as thousands separator only when grouping is unambiguous.
    m = re.search(r"(?<!\d)(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)(?!\d)", text)
    if not m:
        return None
    try:
        v = m.group(1)
        if "," in v and "." not in v and not re.fullmatch(r"\d{1,3}(?:,\d{3})+",v):
            v = v.replace(",", ".")
        else:
            v = v.replace(",", "")
        return str(Decimal(v).quantize(Decimal("0.01")))
    except InvalidOperation:
        return None

def currency(text):
    up = text.upper()
    for symbol, code in [("USD","USD"),("EUR","EUR"),("GBP","GBP"),("PKR","PKR"),("€","EUR"),("£","GBP")]:
        if symbol in up:
            return code
    # A bare $ symbol is intentionally not assumed to be USD.
    return "$" if "$" in text else ""

def validate_url(url):
    u = urlsplit(url)
    try:
        port = u.port
    except ValueError as exc:
        raise ValueError("Invalid URL port") from exc
    if u.scheme not in ("https","http") or not u.hostname or u.username or u.password or u.fragment:
        raise ValueError("Use a public HTTP(S) URL, without credentials or fragments.")
    if port not in (None, 80 if u.scheme == "http" else 443):
        raise ValueError("Only default HTTP(S) ports are supported.")
    if len(url)>2000 or any(ord(c)<32 or c.isspace() for c in url):
        raise ValueError("Invalid URL characters or length.")
    return u

def public_addresses(host, port):
    ips = sorted({a[4][0] for a in socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)})
    if not ips or any(not ipaddress.ip_address(i).is_global for i in ips):
        raise ValueError("Private, loopback, link-local and reserved destinations are blocked.")
    return ips

def fetch_public(url, limit=MAX_BYTES):
    """Resolve once and pin the connection to a validated public IP, retaining HTTPS SNI."""
    u=validate_url(url)
    port=u.port or (443 if u.scheme=="https" else 80)
    host=u.hostname.encode("idna").decode()
    ip=public_addresses(host,port)[0]
    conn=(http.client.HTTPSConnection(host,port,timeout=12,context=ssl.create_default_context())
          if u.scheme=="https" else http.client.HTTPConnection(host,port,timeout=12))
    conn._create_connection=lambda address,timeout=None,source_address=None: socket.create_connection((ip,port),timeout,source_address)
    path=u.path or "/"
    if u.query: path+="?"+u.query
    try:
        conn.request("GET",path,headers={"User-Agent":AGENT,"Accept":"text/html,text/plain","Accept-Encoding":"identity","Connection":"close"})
        res=conn.getresponse()
        status=res.status
        if status!=200:
            return status,"",""
        ctype=res.getheader("Content-Type","").lower()
        if not any(x in ctype for x in ("text/html","text/plain","application/xhtml+xml")):
            raise ValueError("Unsupported response type.")
        data=res.read(limit+1)
        if len(data)>limit: raise ValueError("Response exceeds size limit.")
        charset=re.search(r"charset=([\w-]+)",ctype)
        try: body=data.decode(charset.group(1) if charset else "utf-8",errors="replace")
        except LookupError: body=data.decode("utf-8",errors="replace")
        return status,ctype,body
    finally:
        conn.close()

class Fetcher:
    def __init__(self, transport=fetch_public, sleep=time.sleep):
        self.transport=transport
        self.sleep=sleep
        self.robots={}
        self.last={}
        self.blocked=set()
    def _request(self,url):
        u=validate_url(url)
        host=u.hostname.lower()
        wait=2-(time.monotonic()-self.last.get(host,-1e8))
        if wait>0:self.sleep(wait)
        try:return self.transport(url)
        finally:self.last[host]=time.monotonic()
    def fetch(self,url):
        u=validate_url(url)
        origin=f"{u.scheme}://{u.netloc}"
        if u.hostname.lower() in self.blocked:
            raise ValueError("Source blocked or rate limited earlier in this run; skipped.")
        if origin not in self.robots:
            status,_,txt=self._request(origin+"/robots.txt")
            if status==404:
                rp=RobotFileParser();rp.parse(["User-agent: *","Allow: /"])
            elif status==200:
                rp=RobotFileParser();rp.parse(txt.splitlines())
            else: raise ValueError(f"Could not verify robots.txt (HTTP {status}); skipped.")
            self.robots[origin]=rp
        rp=self.robots[origin]
        if not rp.can_fetch("NexoraExtract",url):
            raise ValueError("Blocked by robots.txt.")
        delay=rp.crawl_delay("NexoraExtract") or rp.crawl_delay("*") or 2
        if delay>30: raise ValueError("Requested crawl delay exceeds interactive limit; skipped.")
        extra=delay-(time.monotonic()-self.last.get(u.hostname.lower(),-1e8))
        if extra>0:self.sleep(extra)
        status,_,body=self._request(url)
        # One bounded retry only for transient server failures; never retry 403/429.
        if status in (502,503,504):
            self.sleep(max(2,delay))
            status,_,body=self._request(url)
        if status in (403,429): self.blocked.add(u.hostname.lower())
        if status!=200: raise ValueError(f"HTTP {status}; no redirect or challenge bypass attempted.")
        return body

def evaluate(node, expression):
    if len(expression)>300 or not expression: raise ValueError("XPath must be 1–300 characters.")
    try: result=node.xpath(expression)
    except etree.XPathError as exc: raise ValueError("Invalid XPath expression") from exc
    if not isinstance(result,list): return [result]
    return result

def extract(body,url,source,card=DEFAULT_CARD,fields=None):
    fields=fields or DEFAULT_FIELDS
    doc=html.fromstring(body)
    cards=evaluate(doc,card)
    rows=[]
    if not cards: return rows
    for node in cards[:MAX_ROWS]:
        if not isinstance(node,etree._Element): continue
        row={}
        for field,xp in fields.items():
            vals=evaluate(node,xp)
            row[field]=next((normalize(v) for v in vals if normalize(v)),"")
        if not row.get("name"): continue
        link=urljoin(url,row.get("url","")) if row.get("url") else ""
        try: validate_url(link)
        except (ValueError,TypeError): link=""
        row.update(url=link,source=source,price_value=parse_price(row.get("price","")),currency=currency(row.get("price","")),captured_at=now())
        rows.append(row)
    return rows

def clean(rows):
    seen=set();output=[];duplicates=0;missing=0
    for row in rows:
        key=(row["source"],row["url"] or row["name"].casefold())
        if key in seen:
            duplicates+=1;continue
        seen.add(key)
        if not row.get("price_value") or not row.get("availability"):missing+=1
        output.append(row)
    return output,{"duplicates":duplicates,"missing":missing,"extracted":len(rows),"records":len(output)}

def compare(rows):
    groups={}
    for r in rows:
        if r["price_value"] is None or not r["currency"]: continue
        groups.setdefault((r["name"].casefold(),r["currency"]),[]).append(r)
    out=[]
    for (_,cur),items in groups.items():
        if len({r["source"] for r in items})<2:continue
        items=sorted(items,key=lambda r:Decimal(r["price_value"]))
        out.append({"name":items[0]["name"],"currency":cur,"lowest":items[0]["price_value"],"highest":items[-1]["price_value"],"best_source":items[0]["source"],"sources":len({r["source"] for r in items})})
    return sorted(out,key=lambda x:x["name"])

COLUMNS=["name","price","price_value","currency","availability","source","url","captured_at"]
def safe_cell(v):
    s="" if v is None else str(v)
    return "'"+s if s.lstrip().startswith(("=","+","-","@")) else s

def export_rows(rows,fmt):
    if fmt=="json":return json.dumps(rows,ensure_ascii=False,indent=2).encode(),"application/json"
    if fmt=="csv":
        out=io.StringIO();w=csv.writer(out);w.writerow(COLUMNS)
        w.writerows([[safe_cell(r.get(c)) for c in COLUMNS] for r in rows])
        return out.getvalue().encode("utf-8-sig"),"text/csv"
    if fmt=="xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
        wb=Workbook();ws=wb.active;ws.title="Products";ws.append(COLUMNS)
        for cell in ws[1]:cell.font=Font(bold=True,color="FFFFFF");cell.fill=PatternFill("solid",fgColor="143F56")
        for row in rows:ws.append([safe_cell(row.get(c)) for c in COLUMNS])
        ws.freeze_panes="A2";ws.auto_filter.ref=ws.dimensions
        for i,c in enumerate(COLUMNS,1):ws.column_dimensions[get_column_letter(i)].width=min(55,max(16,len(c)+5))
        out=io.BytesIO();wb.save(out);return out.getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    raise ValueError("Unsupported export format")

"""公网 IP 变动监控：每 10 秒轮询几个查 IP 的网站，2 个以上给出同一个新 IP 才调用通知接口。"""
import asyncio
import ipaddress
import logging
import os
import re
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import httpx
from fastapi import FastAPI

# IP 变动时执行的脚本，新 IP 作为第一个参数传入，里面写 curl
NOTIFY_SCRIPT = os.getenv("NOTIFY_SCRIPT", "notify.sh")
INTERVAL = int(os.getenv("CHECK_INTERVAL", "10"))    # 轮询间隔（秒）
CONFIRM = int(os.getenv("CONFIRM_COUNT", "2"))       # 几个源一致才算数
LOG_DAYS = int(os.getenv("LOG_KEEP_DAYS", "60"))     # 日志保留天数
DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))
STATE_FILE = DATA_DIR / "last_ip.txt"                # 上一次记录的 IP

# 查公网 IP 的网站，每轮从不同位置开始依次问，凑够 CONFIRM 个一致就停
SOURCES = [
    "http://ip.3322.net",
    "https://myip.ipip.net",
    "http://ddns.oray.com/checkip",
    "https://checkip.amazonaws.com",
    "http://ifconfig.me/ip",
    "https://api.ip.sb/ip",
]

# ---------- 日志：每天一个文件，保留 LOG_DAYS 天，同时输出到控制台 ----------
LOG_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)
_fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
_file = TimedRotatingFileHandler(LOG_DIR / "app.log", when="midnight", backupCount=LOG_DAYS, encoding="utf-8")
_file.setFormatter(_fmt)
_console = logging.StreamHandler()
_console.setFormatter(_fmt)
log = logging.getLogger("ipwatch")
log.setLevel(logging.INFO)
log.addHandler(_file)
log.addHandler(_console)
logging.getLogger("uvicorn").addHandler(_file)         # 服务自身日志也进文件
logging.getLogger("uvicorn.access").addHandler(_file)  # 访问本服务接口的日志也进文件

IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

state = {
    "last_ip": STATE_FILE.read_text().strip() if STATE_FILE.exists() else None,
    "current_ip": None,
    "last_check": None,
    "last_notify": None,
}
_round = 0


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


async def fetch_ip(client: httpx.AsyncClient, url: str) -> str | None:
    """问一个网站要公网 IP，拿不到或不是合法公网 IPv4 返回 None。"""
    try:
        r = await client.get(url)
        text = r.text.strip()[:200]
        m = IP_RE.search(text)
        if r.status_code == 200 and m and ipaddress.ip_address(m.group()).is_global:
            log.info("查询 %s -> %s", url, m.group())
            return m.group()
        log.warning("查询 %s 结果无效 status=%s body=%r", url, r.status_code, text)
    except Exception as e:
        log.warning("查询 %s 失败: %r", url, e)
    return None


async def detect_ip(client: httpx.AsyncClient) -> str | None:
    """依次问各个网站，直到有 CONFIRM 个给出同一个 IP；凑不够返回 None。"""
    global _round
    start = (_round * CONFIRM) % len(SOURCES)
    _round += 1
    votes: Counter[str] = Counter()
    for url in SOURCES[start:] + SOURCES[:start]:
        ip = await fetch_ip(client, url)
        if ip:
            votes[ip] += 1
            if votes[ip] >= CONFIRM:
                return ip
    log.warning("本轮没有 %d 个源给出一致的 IP，票数: %s", CONFIRM, dict(votes))
    return None


async def notify(ip: str) -> bool:
    """执行 notify.sh <ip>，输出写进日志，退出码为 0 算成功。"""
    state["last_notify"] = now()
    try:
        proc = await asyncio.create_subprocess_exec(
            "sh", NOTIFY_SCRIPT, ip, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=120)
    except asyncio.TimeoutError:
        proc.kill()
        log.error("通知脚本 推送IP=%s 超时", ip)
        return False
    log.info("通知脚本 推送IP=%s 退出码=%s 输出:\n%s", ip, proc.returncode, out.decode(errors="replace").strip())
    return proc.returncode == 0


def save_ip(ip: str):
    state["last_ip"] = ip
    STATE_FILE.write_text(ip)


async def watch():
    log.info("启动监控，通知脚本 %s，上次记录的 IP=%s，间隔 %d 秒", NOTIFY_SCRIPT, state["last_ip"], INTERVAL)
    # local_address=0.0.0.0 强制走 IPv4
    transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
    async with httpx.AsyncClient(transport=transport, timeout=5, headers={"User-Agent": "curl/8.5.0"}) as client:
        while True:
            try:
                ip = await detect_ip(client)
                state["last_check"] = now()
                if ip:
                    state["current_ip"] = ip
                    if state["last_ip"] is None:
                        # 第一次运行：只记录，不通知
                        log.info("首次运行，记录当前 IP=%s", ip)
                        save_ip(ip)
                    elif ip != state["last_ip"]:
                        log.info("IP 变动: %s -> %s", state["last_ip"], ip)
                        if await notify(ip):
                            save_ip(ip)
                        else:
                            log.error("通知脚本失败，%d 秒后重试", INTERVAL)
            except Exception:
                log.exception("本轮检查出错")
            await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(watch())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)


@app.get("/status")
async def status():
    """查看当前状态。"""
    return state

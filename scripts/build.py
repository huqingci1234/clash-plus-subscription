#!/usr/bin/env python3
"""Aggregate recently updated public Clash feeds, deduplicate and probe with Mihomo."""
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCES_FILE = ROOT / "sources.json"
DELAY_URL = os.getenv("DELAY_TEST_URL", "https://www.gstatic.com/generate_204")
MAX_DELAY = int(os.getenv("MAX_DELAY_MS", "5000"))
TIMEOUT_MS = int(os.getenv("TEST_TIMEOUT_MS", "6000"))
WORKERS = int(os.getenv("TEST_WORKERS", "30"))
MAX_NODES = int(os.getenv("MAX_NODES", "1800"))
SOURCE_MAX_AGE_DAYS = int(os.getenv("SOURCE_MAX_AGE_DAYS", "15"))
MIHOMO = os.getenv("MIHOMO_BIN", "mihomo")
API = "http://127.0.0.1:19090"
SECRET = "clash-health-check-local-only"
HEADERS = {"User-Agent": "clash-plus-subscription-aggregator/1.0"}

def parse_yaml(raw: bytes):
    text = raw.decode("utf-8-sig", errors="replace").strip()
    try:
        data = yaml.safe_load(text)
    except Exception:
        import base64
        data = yaml.safe_load(base64.b64decode(text).decode("utf-8-sig"))
    if isinstance(data, list):
        return {"proxies": data}
    return data if isinstance(data, dict) else {}

def source_is_fresh(source):
    repo = source["repo"]
    path = source["path"]
    api_url = f"https://api.github.com/repos/{repo}/commits"
    response = requests.get(api_url, params={"path": path, "per_page": 1}, headers=HEADERS, timeout=20)
    response.raise_for_status()
    commits = response.json()
    if not commits:
        return False, None, "未找到该文件的提交记录"
    date_text = commits[0]["commit"]["committer"]["date"]
    updated = datetime.fromisoformat(date_text.replace("Z", "+00:00"))
    age_days = (datetime.now(timezone.utc) - updated).total_seconds() / 86400
    return age_days <= SOURCE_MAX_AGE_DAYS, date_text, f"{age_days:.1f} 天前更新"

def node_fingerprint(proxy):
    data = {k: v for k, v in proxy.items() if k not in {"name", "type"}}
    data["type"] = proxy.get("type")
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def collect_sources():
    sources = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    collected, source_report = [], []
    seen = set()
    name_counts = {}
    for source in sources:
        report = {"name": source["name"], "url": source["url"], "fresh": False, "fetched": 0, "added": 0}
        try:
            fresh, updated, note = source_is_fresh(source)
            report["last_commit"] = updated
            report["freshness"] = note
            if not fresh:
                report["result"] = "跳过：文件超过 15 天未更新"
                source_report.append(report)
                continue
            response = requests.get(source["url"], headers=HEADERS, timeout=60)
            response.raise_for_status()
            data = parse_yaml(response.content)
            proxies = data.get("proxies", []) if isinstance(data, dict) else []
            if not isinstance(proxies, list):
                raise RuntimeError("YAML 中没有有效 proxies 列表")
            report["fresh"] = True
            for item in proxies:
                if not isinstance(item, dict) or not item.get("name") or not item.get("type") or not item.get("server") or not item.get("port"):
                    continue
                fingerprint = node_fingerprint(item)
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                proxy = dict(item)
                base_name = str(proxy["name"]).strip()
                count = name_counts.get(base_name, 0) + 1
                name_counts[base_name] = count
                if count > 1:
                    proxy["name"] = f"{base_name} [{count}]"
                proxy["_source"] = source["name"]
                collected.append(proxy)
                report["added"] += 1
            report["fetched"] = len(proxies)
            report["result"] = "已合并"
        except Exception as exc:
            report["result"] = f"抓取失败：{str(exc)[:180]}"
        source_report.append(report)
        print(f"[source] {source['name']}: {report.get('result')}, 新增 {report['added']}")
    if not collected:
        raise RuntimeError("最近 15 天内没有抓取到有效节点，保留上一次订阅。")
    if len(collected) > MAX_NODES:
        print(f"节点总数 {len(collected)} 超过上限，按来源顺序保留前 {MAX_NODES} 个")
        collected = collected[:MAX_NODES]
    for proxy in collected:
        proxy.pop("_source", None)
    return collected, source_report

def api_get(path, timeout=3):
    req = Request(f"{API}{path}", headers={"Authorization": f"Bearer {SECRET}"})
    with urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))

def wait_for_api(proc):
    for _ in range(60):
        if proc.poll() is not None:
            raise RuntimeError("Mihomo 启动失败，检查合并后的节点配置。")
        try:
            api_get("/version")
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError("等待 Mihomo 控制接口启动超时。")

def check_proxy(proxy):
    name = str(proxy["name"])
    path = f"/proxies/{quote(name, safe='')}/delay?timeout={TIMEOUT_MS}&url={quote(DELAY_URL, safe='')}"
    try:
        result = api_get(path, timeout=TIMEOUT_MS / 1000 + 4)
        delay = int(result.get("delay", 0))
        if 0 < delay <= MAX_DELAY:
            return name, delay, None
        return name, None, f"延迟无效或超过阈值（{delay}ms）"
    except Exception as exc:
        return name, None, str(exc)[:180]

def main():
    proxies, source_report = collect_sources()
    print(f"多来源去重后候选节点：{len(proxies)} 个")
    test_config = {
        "mixed-port": 17890, "allow-lan": False, "mode": "rule", "log-level": "error",
        "external-controller": "127.0.0.1:19090", "secret": SECRET, "ipv6": False,
        "proxies": proxies,
    }
    with tempfile.TemporaryDirectory(prefix="mihomo-health-") as temp:
        config_path = Path(temp) / "config.yaml"
        config_path.write_text(yaml.safe_dump(test_config, allow_unicode=True, sort_keys=False), encoding="utf-8")
        proc = subprocess.Popen([MIHOMO, "-d", temp, "-f", str(config_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_for_api(proc)
            with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
                results = list(pool.map(check_proxy, proxies))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    healthy = {name: delay for name, delay, error in results if delay is not None}
    failed = [(name, error) for name, delay, error in results if delay is None]
    print(f"健康节点：{len(healthy)}；未通过：{len(failed)}；阈值：{MAX_DELAY}ms")
    if not healthy:
        raise RuntimeError("本轮没有通过检测的节点，保留上一次订阅。")

    healthy_proxies = [p for p in proxies if p["name"] in healthy]
    node_names = [p["name"] for p in healthy_proxies]
    output = {
        "mixed-port": 7890,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "info",
        "ipv6": False,
        "proxies": healthy_proxies,
        "proxy-groups": [
            {"name": "🚀 节点选择", "type": "select", "proxies": ["♻️ 自动测速", "DIRECT"] + node_names},
            {"name": "♻️ 自动测速", "type": "url-test", "proxies": node_names, "url": DELAY_URL, "interval": 300, "tolerance": 100},
        ],
        "rules": ["MATCH,🚀 节点选择"],
    }
    out_dir = ROOT / "output"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "config.yaml").write_text(yaml.safe_dump(output, allow_unicode=True, sort_keys=False), encoding="utf-8")
    status = {
        "checked_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_window_days": SOURCE_MAX_AGE_DAYS,
        "sources_total": len(source_report),
        "sources_fresh": sum(1 for s in source_report if s["fresh"]),
        "sources": source_report,
        "candidate_nodes_after_dedup": len(proxies),
        "healthy": len(healthy),
        "failed": len(failed),
        "max_delay_ms": MAX_DELAY,
        "delay_test_url": DELAY_URL,
        "nodes": [{"name": n, "delay_ms": d} for n, d in sorted(healthy.items(), key=lambda x: x[1])],
    }
    (out_dir / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("已生成多来源合并订阅 output/config.yaml 与 output/status.json")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        sys.exit(1)

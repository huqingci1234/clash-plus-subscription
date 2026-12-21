#!/usr/bin/env python3
"""Fetch upstream Clash YAML, test proxies with Mihomo, publish healthy nodes."""
import concurrent.futures, json, os, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
import requests, yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCE_URL = os.getenv("SOURCE_URL", "https://raw.githubusercontent.com/haiwanai/free-nodes/main/sub.yaml")
DELAY_URL = os.getenv("DELAY_TEST_URL", "https://www.gstatic.com/generate_204")
MAX_DELAY = int(os.getenv("MAX_DELAY_MS", "5000"))
TIMEOUT_MS = int(os.getenv("TEST_TIMEOUT_MS", "8000"))
WORKERS = int(os.getenv("TEST_WORKERS", "20"))
MIHOMO = os.getenv("MIHOMO_BIN", "mihomo")
API = "http://127.0.0.1:19090"
SECRET = "clash-health-check-local-only"

def fetch_config():
    response = requests.get(SOURCE_URL, timeout=30)
    response.raise_for_status()
    raw = response.content
    try:
        data = yaml.safe_load(raw.decode("utf-8-sig"))
    except Exception:
        import base64
        data = yaml.safe_load(base64.b64decode(raw).decode("utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("proxies"), list):
        raise RuntimeError("上游不是有效 Clash YAML，停止发布以保护旧订阅。")
    data["proxies"] = [p for p in data["proxies"] if isinstance(p, dict) and p.get("name") and p.get("type") and p.get("server") and p.get("port")]
    if not data["proxies"]:
        raise RuntimeError("上游没有可检测节点，停止发布。")
    return data

def api_get(path, timeout=3):
    req = Request(f"{API}{path}", headers={"Authorization": f"Bearer {SECRET}"})
    with urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))

def wait_for_api(proc):
    for _ in range(60):
        if proc.poll() is not None:
            raise RuntimeError("Mihomo 启动失败，请检查节点配置或核心版本。")
        try:
            api_get("/version")
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError("等待 Mihomo 控制接口超时。")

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
    source = fetch_config()
    proxies = source["proxies"]
    print(f"上游节点：{len(proxies)} 个")
    test_config = {"mixed-port": 17890, "allow-lan": False, "mode": "rule", "log-level": "error",
                   "external-controller": "127.0.0.1:19090", "secret": SECRET, "ipv6": False, "proxies": proxies}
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
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: proc.kill()

    healthy = {name: delay for name, delay, error in results if delay is not None}
    failed = [(name, error) for name, delay, error in results if delay is None]
    print(f"健康节点：{len(healthy)}；未通过：{len(failed)}；阈值：{MAX_DELAY}ms")
    if not healthy:
        raise RuntimeError("本轮没有可用节点，保留上一次发布结果。")

    output = dict(source)
    output["proxies"] = [p for p in proxies if p["name"] in healthy]
    available = set(healthy)
    groups = output.get("proxy-groups")
    if isinstance(groups, list):
        group_names = {g.get("name") for g in groups if isinstance(g, dict)}
        cleaned = []
        for group in groups:
            if not isinstance(group, dict): continue
            members = group.get("proxies")
            if isinstance(members, list):
                group = dict(group)
                group["proxies"] = [m for m in members if m in available or m in {"DIRECT", "REJECT", "PASS", "COMPATIBLE"} or m in group_names]
            cleaned.append(group)
        output["proxy-groups"] = cleaned

    out_dir = ROOT / "output"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "config.yaml").write_text(yaml.safe_dump(output, allow_unicode=True, sort_keys=False), encoding="utf-8")
    status = {"source": SOURCE_URL, "checked_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "total": len(proxies), "healthy": len(healthy), "failed": len(failed), "max_delay_ms": MAX_DELAY,
              "delay_test_url": DELAY_URL, "nodes": [{"name": n, "delay_ms": d} for n, d in sorted(healthy.items(), key=lambda x: x[1])]}
    (out_dir / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("已生成 output/config.yaml 与 output/status.json")

if __name__ == "__main__":
    try: main()
    except Exception as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        sys.exit(1)

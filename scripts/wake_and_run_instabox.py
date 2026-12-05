"""
安全自动唤醒 InstaBox 云电脑并执行 4K 渲染任务，完成后无论成败强制 suspend 休眠（防 8 小时冷却）。
安全规范：INSTABOX_API_KEY 必须存在 GitHub 仓库 Secrets 中，绝不写入任何明文文件！
"""
import os
import sys
import json
import time
import uuid
import urllib.request

API_BASE = "https://api.instabox.sh"
UA = "FrontierTechDailyRunner/1.0"


def api_req(api_key: str, method: str, path: str, body: dict | None = None, mutating: bool = False):
    headers = {
        "X-API-Key": api_key,
        "User-Agent": UA,
        "Accept": "application/json",
    }
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    if mutating:
        headers["Idempotency-Key"] = str(uuid.uuid4())
    req = urllib.request.Request(API_BASE + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=180) as resp:
        raw = resp.read().decode("utf-8")
        return resp.status, json.loads(raw) if raw.strip() else {}


def main():
    api_key = os.environ["INSTABOX_API_KEY"]
    machine_name = os.environ.get("INSTABOX_MACHINE_NAME", "lp")
    report_type = os.environ.get("REPORT_TYPE", "daily_ai_github")
    target_minutes = os.environ.get("TARGET_MINUTES", "35")

    _, resp = api_req(api_key, "GET", "/v1/machines")
    machines = resp if isinstance(resp, list) else resp.get("machines", resp.get("data", []))
    target = next((m for m in machines if m.get("name") == machine_name), machines[0] if machines else None)
    if not target:
        raise RuntimeError(f"InstaBox machine '{machine_name}' not found.")

    mid = target["id"]
    print(f"[INSTABOX] Target machine: {target.get('name')} (state={target.get('state')})")

    try:
        # 1. 若休眠则自动唤醒并轮询就绪
        if target.get("state") != "running" or not (target.get("runtime") or {}).get("ready"):
            if target.get("state") == "suspended":
                print("[INSTABOX] Waking machine...")
                api_req(api_key, "POST", f"/v1/machines/{mid}/resume", body={}, mutating=True)
            for _ in range(60):
                time.sleep(2)
                _, info = api_req(api_key, "GET", f"/v1/machines/{mid}")
                m_info = info.get("machine", info)
                if m_info.get("state") == "running" and (m_info.get("runtime") or {}).get("ready"):
                    print("[INSTABOX] Machine is running and ready.")
                    break
            else:
                raise RuntimeError("Timed out waiting for InstaBox machine to wake up.")

        # 2. 在 4 核 8G 云电脑上同步最新代码并运行 4K 流水线（安全通过环境变量传入，不落盘）
        env_exports = {
            "REPORT_TYPE": report_type,
            "TARGET_MINUTES": target_minutes,
            "GITHUB_TOKEN": os.environ.get("GITHUB_TOKEN", ""),
            "GITHUB_MODEL": os.environ.get("GITHUB_MODEL", "openai/gpt-4.1"),
            "YT_CLIENT_ID": os.environ.get("YT_CLIENT_ID", ""),
            "YT_CLIENT_SECRET": os.environ.get("YT_CLIENT_SECRET", ""),
            "YT_REFRESH_TOKEN": os.environ.get("YT_REFRESH_TOKEN", ""),
            "YT_PRIVACY_STATUS": os.environ.get("YT_PRIVACY_STATUS", "private"),
        }
        export_prefix = " ".join(f"{k}={json.dumps(v)}" for k, v in env_exports.items())
        remote_cmd = (
            "set -e; "
            "cd /data/workspace/frontier-tech-daily-youtube && git pull origin main && "
            "pip3 install -q -r requirements.txt && "
            f"{export_prefix} python3 src/pipeline.py && "
            "git add data/ && (git diff --staged --quiet || git commit -m 'chore: publish 4K briefing via InstaBox') && git push origin main"
        )
        print(f"[INSTABOX] Running {report_type} ({target_minutes} min) on 4 vCPU cloud computer...")
        _, exec_res = api_req(api_key, "POST", f"/v1/machines/{mid}/exec", body={"cmd": remote_cmd}, mutating=True)
        print(exec_res.get("stdout", ""))
        if exec_res.get("stderr"):
            print(exec_res.get("stderr", ""), file=sys.stderr)
        if exec_res.get("exitCode", 1) != 0:
            raise RuntimeError(f"Remote pipeline failed with exitCode={exec_res.get('exitCode')}")
    finally:
        # 3. 无论成功还是失败，立即强制休眠云电脑，绝不触发 8 小时冷却
        print("[INSTABOX] Suspending machine cleanly...")
        try:
            api_req(api_key, "POST", f"/v1/machines/{mid}/suspend", body={}, mutating=True)
            print("[INSTABOX] Machine suspended.")
        except Exception as e:
            print(f"[WARN] Failed to suspend machine: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()

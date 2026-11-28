import json
import subprocess
import sys
import time


PORTS = [8000, 8001, 8002, 8003, 8004, 8005]


def get_service_processes() -> dict[int, tuple[int, bool]]:
    ports = ",".join(str(port) for port in PORTS)
    script = f"""
$ports = @({ports})
$listeners = Get-NetTCPConnection -State Listen -LocalPort $ports -ErrorAction SilentlyContinue
$processes = @{{}}
Get-CimInstance Win32_Process | ForEach-Object {{
    $processes[[int]$_.ProcessId] = $_
}}
$targets = @()
foreach ($listener in $listeners) {{
    $port = [int]$listener.LocalPort
    $current = $processes[[int]$listener.OwningProcess]
    $target = [int]$listener.OwningProcess
    $isUvicorn = $false
    while ($null -ne $current) {{
        $command = [string]$current.CommandLine
        if ($command -match '(?i)(-m\\s+uvicorn|uvicorn)' -and
            $command -match ('(?i)--port\\s+' + $port + '(?:\\s|$)')) {{
            $target = [int]$current.ProcessId
            $isUvicorn = $true
            break
        }}
        $parentId = [int]$current.ParentProcessId
        if (-not $processes.ContainsKey($parentId)) {{
            break
        }}
        $current = $processes[$parentId]
    }}
    $targets += [PSCustomObject]@{{
        Port = $port
        ProcessId = $target
        IsUvicorn = $isUvicorn
    }}
}}
ConvertTo-Json -InputObject @($targets) -Compress
"""
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Could not inspect service ports.")

    output = result.stdout.strip()
    if not output:
        return {}

    records = json.loads(output)
    if isinstance(records, dict):
        records = [records]
    return {
        int(record["Port"]): (
            int(record["ProcessId"]),
            record["IsUvicorn"] in (True, "true", "True"),
        )
        for record in records
    }


def stop():
    if sys.platform != "win32":
        print("stop_all.py currently supports Windows only.")
        return 1

    try:
        services = get_service_processes()
    except (OSError, RuntimeError, json.JSONDecodeError) as error:
        print(f"[ERROR] Could not inspect service processes: {error}")
        return 1

    if not services:
        print("No services are listening on ports 8000-8005.")
        return 0

    stopped = True
    for port, (process_id, is_uvicorn) in sorted(services.items()):
        if not is_uvicorn:
            print(
                f"[SKIP] Port {port} is owned by a non-Uvicorn process "
                f"(PID: {process_id}); leaving it running."
            )
            stopped = False
            continue

        result = subprocess.run(
            ["taskkill", "/PID", str(process_id), "/T", "/F"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            print(f"[OK] Stopped service on port {port} (PID: {process_id})")
        else:
            details = result.stderr.strip() or result.stdout.strip()
            print(f"[ERROR] Could not stop PID {process_id} on port {port}: {details}")
            stopped = False

    time.sleep(1)
    try:
        remaining = get_service_processes()
    except (OSError, RuntimeError, json.JSONDecodeError) as error:
        print(f"[ERROR] Could not verify stopped services: {error}")
        return 1

    for port, (process_id, _) in sorted(remaining.items()):
        print(f"[ERROR] Port {port} is still in use (PID: {process_id})")
        stopped = False

    if stopped:
        print("All services on ports 8000-8005 have stopped.")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(stop())
